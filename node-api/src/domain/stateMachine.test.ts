import { describe, expect, it } from "vitest";
import { canTransition, resolveNextState, TERMINAL_STATES } from "./stateMachine";

describe("stateMachine", () => {
  it("allows linear forward progression", () => {
    expect(canTransition("INIT", "COLLECTING_REASON")).toBe(true);
    expect(canTransition("COLLECTING_REASON", "COLLECTING_INCOME")).toBe(true);
    expect(canTransition("COLLECTING_INCOME", "OFFERING_PLAN")).toBe(true);
    expect(canTransition("OFFERING_PLAN", "NEGOTIATING")).toBe(true);
    expect(canTransition("NEGOTIATING", "RESOLVED")).toBe(true);
  });

  it("rejects illegal jumps", () => {
    expect(canTransition("INIT", "RESOLVED")).toBe(false);
    expect(canTransition("INIT", "OFFERING_PLAN")).toBe(false);
    expect(canTransition("COLLECTING_REASON", "OFFERING_PLAN")).toBe(false);
  });

  it("treats terminal states as absorbing", () => {
    for (const t of TERMINAL_STATES) {
      expect(canTransition(t, t)).toBe(false);
      expect(canTransition(t, "OFFERING_PLAN")).toBe(false);
    }
  });

  it("allows escalation from any non-terminal state", () => {
    expect(canTransition("INIT", "ESCALATED")).toBe(true);
    expect(canTransition("COLLECTING_REASON", "ESCALATED")).toBe(true);
    expect(canTransition("NEGOTIATING", "ESCALATED")).toBe(true);
  });

  it("resolveNextState overrides illegal AI suggestions", () => {
    const r = resolveNextState("INIT", "RESOLVED");
    expect(r.overridden).toBe(true);
    expect(r.next).toBe("INIT");
  });

  it("resolveNextState passes through legal suggestions", () => {
    const r = resolveNextState("INIT", "COLLECTING_REASON");
    expect(r.overridden).toBe(false);
    expect(r.next).toBe("COLLECTING_REASON");
  });

  it("resolveNextState treats unknown values as no-op without flagging override", () => {
    const r = resolveNextState("INIT", null);
    expect(r.next).toBe("INIT");
    expect(r.overridden).toBe(false);
  });

  it("resolveNextState flags garbage suggestions as overridden", () => {
    const r = resolveNextState("INIT", "NUKE_DATABASE");
    expect(r.next).toBe("INIT");
    expect(r.overridden).toBe(true);
  });
});
