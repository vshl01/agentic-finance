import type { NextFunction, Request, Response } from "express";
import { ZodError } from "zod";
import { HttpError } from "../lib/errors";
import { logger } from "../lib/logger";

export function errorHandler(
  err: unknown,
  _req: Request,
  res: Response,
  _next: NextFunction,
) {
  if (err instanceof ZodError) {
    return res.status(400).json({
      error: "VALIDATION_ERROR",
      message: "Invalid request payload",
      details: err.flatten(),
    });
  }

  if (err instanceof HttpError) {
    return res
      .status(err.status)
      .json({ error: err.code, message: err.message, details: err.details });
  }

  logger.error({ err }, "unhandled error");
  return res.status(500).json({ error: "INTERNAL_ERROR", message: "Something went wrong" });
}
