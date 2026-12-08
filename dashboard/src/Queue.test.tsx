import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { Queue } from "./Queue";
import { idle, mockApi, refusal, run, summary } from "./testing";

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

const claims = [
  summary("CLM-1001", "waiting"),
  summary("CLM-1002", "waiting", 1250),
  summary("CLM-1003", "awaiting_sign_off", 1250),
  summary("CLM-1004", "needs_handler"),
];

it("shows the claims with their states and counts", async () => {
  mockApi({
    "GET /api/agent": idle,
    "GET /api/claims": claims,
    "GET /api/runs/latest": run(),
  });
  render(<Queue />);
  expect(await screen.findByText("CLM-1002")).toBeDefined();
  expect(screen.getAllByText("$1,250.00", { selector: "td" })).toHaveLength(2);
  expect(screen.getAllByText("Waiting for sign-off")).toHaveLength(2);
  expect(screen.getAllByText("Needs a handler")).toHaveLength(2);
});

it("shows the to-do list and the summary of the latest run", async () => {
  mockApi({
    "GET /api/agent": idle,
    "GET /api/claims": claims,
    "GET /api/runs/latest": run({
      todos: [
        { text: "CLM-1001", status: "done" },
        { text: "CLM-1002 odd claim", status: "left_for_handler" },
        { text: "Write the summary", status: "todo" },
        { text: "CLM-1003", status: "todo" },
      ],
      missed: ["CLM-1003"],
    }),
  });
  render(<Queue />);
  expect(await screen.findByText("Left for a handler")).toBeDefined();
  expect(screen.getByText("Done")).toBeDefined();
  const link = screen.getAllByRole("link", { name: "CLM-1002" });
  expect(link).toHaveLength(2);
  expect(link[0]?.closest(".todos")).not.toBeNull();
  expect(screen.getByText("Write the summary")).toBeDefined();
  expect(screen.getAllByText("To do").length).toBeGreaterThan(0);
  expect(screen.getByText("Worked 2 claims.")).toBeDefined();
  expect(screen.getByText(/could have worked: CLM-1003/)).toBeDefined();
});

it("starts a run with the cap and then follows the run until it ends", async () => {
  let latest = run({ status: "complete" });
  let agent = idle;
  const calls = mockApi({
    "GET /api/agent": () => agent,
    "GET /api/claims": claims,
    "GET /api/runs/latest": () => latest,
    "POST /api/runs": { id: 2 },
    "POST /api/runs/2/start": { status: "started" },
  });
  render(<Queue />);
  const cap = await screen.findByLabelText(/Claims to work/);
  fireEvent.change(cap, { target: { value: "2" } });
  latest = run({
    id: 2,
    status: "running",
    todos: [{ text: "CLM-1001", status: "in_progress" }],
  });
  agent = { up: true, working: true };
  fireEvent.click(screen.getByRole("button", { name: "Run queue" }));
  expect(
    await screen.findByText("In progress", { selector: ".todos *" }),
  ).toBeDefined();
  expect(calls.find((c) => c.path === "/api/runs")?.body).toEqual({ cap: 2 });
  expect(calls.some((c) => c.path === "/api/runs/2/start")).toBe(true);
  expect(
    screen.getByRole("button", { name: "Run queue" }).hasAttribute("disabled"),
  ).toBe(true);

  const polls = () => calls.filter((c) => c.path === "/api/runs/latest").length;
  const before = polls();
  agent = idle;
  latest = run({
    id: 2,
    status: "complete",
    todos: [{ text: "CLM-1001", status: "done" }],
  });
  await act(() => vi.advanceTimersByTimeAsync(2100));
  expect(polls()).toBeGreaterThan(before);
  expect(
    await screen.findByText("Done", { selector: ".todos *" }),
  ).toBeDefined();
  const after = polls();
  await act(() => vi.advanceTimersByTimeAsync(6000));
  expect(polls()).toBe(after);
});

it("shows why a run could not start", async () => {
  mockApi({
    "GET /api/agent": idle,
    "GET /api/claims": claims,
    "GET /api/runs/latest": run(),
    "POST /api/runs": refusal("A run is already going"),
  });
  render(<Queue />);
  fireEvent.click(await screen.findByRole("button", { name: "Run queue" }));
  expect(await screen.findByText(/A run is already going/)).toBeDefined();
});

it("says so when the agent has not planned yet, and with no run at all", async () => {
  mockApi({
    "GET /api/agent": idle,
    "GET /api/claims": claims,
    "GET /api/runs/latest": run({ status: "running" }),
  });
  render(<Queue />);
  expect(await screen.findByText(/has not planned/)).toBeDefined();
  cleanup();
  mockApi({
    "GET /api/agent": idle,
    "GET /api/claims": claims,
    "GET /api/runs/latest": () => Response.json(null),
  });
  render(<Queue />);
  await screen.findByText("CLM-1001");
  expect(screen.queryByText("To-do list")).toBeNull();
});

it("shows an error when the queue cannot be loaded", async () => {
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("offline")));
  render(<Queue />);
  expect(await screen.findByText(/offline/)).toBeDefined();
});

const button = () => screen.getByRole("button", { name: "Run queue" });

it("lets a stopped run be finished, and says with which cap", async () => {
  mockApi({
    "GET /api/agent": idle,
    "GET /api/claims": [summary("CLM-1001", "in_progress")],
    "GET /api/runs/latest": run({ id: 7, cap: 3, status: "running" }),
  });
  render(<Queue />);
  const note = await screen.findByText(/was stopped/);
  expect(note.textContent).toBe(
    "Run 7 was stopped. Run queue finishes it, with its cap of 3 claims.",
  );
  expect(button().hasAttribute("disabled")).toBe(false);
});

it("can run when only unfinished claims are left", async () => {
  mockApi({
    "GET /api/agent": idle,
    "GET /api/claims": [summary("CLM-1001", "in_progress")],
    "GET /api/runs/latest": run(),
  });
  render(<Queue />);
  await screen.findByText("CLM-1001");
  expect(button().hasAttribute("disabled")).toBe(false);
});

it("says when the agent is not running", async () => {
  mockApi({
    "GET /api/agent": { up: false, working: false },
    "GET /api/claims": claims,
    "GET /api/runs/latest": run(),
  });
  render(<Queue />);
  expect(await screen.findByText("The agent is not running")).toBeDefined();
});
