export class HttpError extends Error {
  constructor(
    public status: number,
    message: string,
    public code: string = "ERROR",
    public details?: unknown,
  ) {
    super(message);
  }
}

export const BadRequest = (msg: string, details?: unknown) =>
  new HttpError(400, msg, "BAD_REQUEST", details);
export const Unauthorized = (msg = "Unauthorized") => new HttpError(401, msg, "UNAUTHORIZED");
export const Forbidden = (msg = "Forbidden") => new HttpError(403, msg, "FORBIDDEN");
export const NotFound = (msg = "Not found") => new HttpError(404, msg, "NOT_FOUND");
export const Conflict = (msg: string) => new HttpError(409, msg, "CONFLICT");
export const TooManyRequests = (msg: string) => new HttpError(429, msg, "RATE_LIMITED");
export const Upstream = (msg: string, details?: unknown) =>
  new HttpError(502, msg, "UPSTREAM_ERROR", details);
