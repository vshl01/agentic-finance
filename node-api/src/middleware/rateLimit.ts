import type { NextFunction, Request, Response } from "express";
import { env } from "../config/env";
import { redis } from "../lib/redis";
import { TooManyRequests } from "../lib/errors";

/**
 * Sliding-hour rate limit keyed by conversation id.
 *
 * Uses a Redis INCR with TTL on first hit. The counter is simple and cheap;
 * we lose a little precision at hour boundaries, which is fine for a
 * per-conversation messaging limit.
 */
export function conversationMessageLimiter() {
  const limit = env.RATE_LIMIT_MESSAGES_PER_HOUR;
  const windowSec = 60 * 60;

  return async function (req: Request, res: Response, next: NextFunction) {
    const conversationId = req.params.id;
    if (!conversationId) return next();

    const key = `ratelimit:conv:${conversationId}:messages`;
    const count = await redis.incr(key);
    if (count === 1) await redis.expire(key, windowSec);

    const remaining = Math.max(0, limit - count);
    res.setHeader("X-RateLimit-Limit", String(limit));
    res.setHeader("X-RateLimit-Remaining", String(remaining));

    if (count > limit) {
      const ttl = await redis.ttl(key);
      res.setHeader("Retry-After", String(Math.max(ttl, 1)));
      return next(
        TooManyRequests(`Message limit (${limit}/hour) exceeded for this conversation`),
      );
    }
    return next();
  };
}
