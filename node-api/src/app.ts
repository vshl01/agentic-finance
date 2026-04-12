import "express-async-errors";
import express from "express";
import cors from "cors";
import helmet from "helmet";
import pinoHttp from "pino-http";
import { logger } from "./lib/logger";
import { authRouter } from "./routes/auth";
import { loansRouter } from "./routes/loans";
import { conversationsRouter } from "./routes/conversations";
import { plansRouter } from "./routes/plans";
import { errorHandler } from "./middleware/errorHandler";

export function createApp() {
  const app = express();

  app.use(helmet());
  app.use(cors());
  app.use(express.json({ limit: "1mb" }));
  app.use(pinoHttp({ logger, autoLogging: { ignore: (req) => req.url === "/api/health" } }));

  app.get("/api/health", (_req, res) => res.json({ status: "ok" }));

  app.use("/api/auth", authRouter);
  app.use("/api/loans", loansRouter);
  app.use("/api/conversations", conversationsRouter);
  app.use("/api/plans", plansRouter);

  app.use((_req, res) => res.status(404).json({ error: "NOT_FOUND", message: "Unknown route" }));
  app.use(errorHandler);

  return app;
}
