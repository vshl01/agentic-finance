import { Router } from "express";
import { z } from "zod";
import { prisma } from "../lib/prisma";
import { requireAuth } from "../middleware/auth";

export const loansRouter = Router();

loansRouter.use(requireAuth);

const createSchema = z.object({
  principal: z.number().positive(),
  outstanding: z.number().nonnegative().optional(),
  interestRate: z.number().min(0).max(1).default(0),
  dueDate: z.coerce.date().optional(),
});

loansRouter.post("/", async (req, res) => {
  const body = createSchema.parse(req.body);
  const loan = await prisma.loan.create({
    data: {
      userId: req.user!.sub,
      principal: body.principal,
      outstanding: body.outstanding ?? body.principal,
      interestRate: body.interestRate,
      dueDate: body.dueDate,
    },
  });
  res.status(201).json(loan);
});

loansRouter.get("/", async (req, res) => {
  const loans = await prisma.loan.findMany({
    where: { userId: req.user!.sub },
    orderBy: { createdAt: "desc" },
  });
  res.json({ loans });
});
