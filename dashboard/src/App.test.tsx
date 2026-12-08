import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { App } from "./App";
import { formatMoney, claimType } from "./format";
import { claim, claimRoutes, mockApi, run, summary } from "./testing";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  window.location.hash = "";
});

const routes = {
  "GET /api/agent": { up: true, working: false },
  "GET /api/claims": [summary("CLM-1001", "waiting")],
  "GET /api/runs/latest": run(),
  "GET /api/instructions": { run: "Run the queue.", claim: "Work a claim." },
  ...claimRoutes(claim()),
};

it("shows the queue first and moves between pages by hash", async () => {
  mockApi(routes);
  render(<App />);
  expect(await screen.findByText("Claims queue")).toBeDefined();

  await act(() => {
    window.location.hash = "#/claims/CLM-1001";
    window.dispatchEvent(new HashChangeEvent("hashchange"));
    return Promise.resolve();
  });
  expect(await screen.findByText("My flight home was canceled.")).toBeDefined();

  await act(() => {
    window.location.hash = "#/instructions";
    window.dispatchEvent(new HashChangeEvent("hashchange"));
    return Promise.resolve();
  });
  expect(await screen.findByText("Run the queue.")).toBeDefined();
});

it("shows the instructions read only", async () => {
  window.location.hash = "#/instructions";
  mockApi(routes);
  render(<App />);
  expect(await screen.findByText("Work a claim.")).toBeDefined();
  expect(screen.queryByRole("textbox")).toBeNull();
  expect(document.querySelector("textarea, input")).toBeNull();
});

it("formats money in dollars and claim types in plain words", () => {
  expect(formatMoney(1250)).toBe("$1,250.00");
  expect(formatMoney(0.5)).toBe("$0.50");
  expect(claimType("baggage_delay")).toBe("Baggage delay");
});
