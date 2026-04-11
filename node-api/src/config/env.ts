import "dotenv/config";
import { z } from "zod";

const schema = z.object({
  DATABASE_URL: z.string().url(),
  JWT_SECRET: z.string().min(16, "JWT_SECRET must be at least 16 chars"),
  AI_SERVICE_URL: z.string().url().default("http://localhost:8000"),
  REDIS_URL: z.string().url().default("redis://localhost:6379"),
  PORT: z.coerce.number().default(3000),
  RATE_LIMIT_MESSAGES_PER_HOUR: z.coerce.number().default(20),
  NODE_ENV: z.enum(["development", "test", "production"]).default("development"),
});

const parsed = schema.safeParse(process.env);
if (!parsed.success) {
  // eslint-disable-next-line no-console
  console.error("Invalid environment configuration:", parsed.error.flatten().fieldErrors);
  process.exit(1);
}

export const env = parsed.data;
