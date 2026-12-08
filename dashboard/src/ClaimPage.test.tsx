import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ClaimPage } from "./ClaimPage";
import { claim, claimRoutes, mockApi, refusal } from "./testing";

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

const decided = claim({
  state: "decided",
  decision: {
    decision: "approve",
    payout: 420,
    explanation: "Covered by the trip delay benefit.",
    policy_section: "Policy wording section 3",
  },
  payment: { amount: 420, signed_off_by: null, signed_off_at: null },
  steps: [
    { id: 1, kind: "action", text: "Read the claim CLM-1001", at: "" },
    { id: 2, kind: "read", text: "Read claims manual section 9", at: "" },
    { id: 3, kind: "read", text: "Read policy wording section 3", at: "" },
  ],
});

it("shows the claim, the policy, the history and the decision", async () => {
  mockApi(claimRoutes(decided));
  render(<ClaimPage id="CLM-1001" />);
  expect(await screen.findByText("My flight home was canceled.")).toBeDefined();
  expect(screen.getByText("Hotel receipt")).toBeDefined();
  expect(screen.getByText(/premium plan with electronics_plus/)).toBeDefined();
  expect(screen.getByText(/Bag arrived late/)).toBeDefined();
  expect(screen.getByText("Covered by the trip delay benefit.")).toBeDefined();
  expect(
    screen.getAllByText("$420.00", { selector: "span.mono" }),
  ).toHaveLength(2);
  expect(screen.getAllByText(/Paid/)).toHaveLength(2);
  expect(screen.queryByRole("button", { name: "Run agent" })).toBeNull();
});

it("lists the sections the agent read and every step", async () => {
  mockApi(claimRoutes(decided));
  render(<ClaimPage id="CLM-1001" />);
  await screen.findByText("Sections read");
  const reads = screen.getAllByText(
    /Read (claims manual|policy wording) section/,
  );
  expect(reads).toHaveLength(4);
  expect(screen.getAllByText("Read the claim CLM-1001")).toHaveLength(1);
});

it("says so when there are no steps or sections yet", async () => {
  mockApi(
    claimRoutes(
      claim({ steps: [{ id: 1, kind: "action", text: "Started", at: "" }] }),
    ),
  );
  render(<ClaimPage id="CLM-1001" />);
  expect(await screen.findByText("No sections read yet.")).toBeDefined();
  cleanup();
  mockApi(claimRoutes(claim()));
  render(<ClaimPage id="CLM-1001" />);
  expect(await screen.findByText("Nothing yet.")).toBeDefined();
});

it("runs the agent on a waiting claim and follows it to a decision", async () => {
  let current = claim();
  const calls = mockApi({
    ...claimRoutes(current),
    "GET /api/claims/CLM-1001": () => current,
    "POST /api/claims/CLM-1001/run": { status: "started" },
  });
  render(<ClaimPage id="CLM-1001" />);
  fireEvent.click(await screen.findByRole("button", { name: "Run agent" }));
  await act(() => vi.advanceTimersByTimeAsync(0));
  expect(calls.some((c) => c.path === "/api/claims/CLM-1001/run")).toBe(true);

  current = claim({
    state: "in_progress",
    steps: [
      { id: 1, kind: "read", text: "Read claims manual section 9", at: "" },
    ],
  });
  await act(() => vi.advanceTimersByTimeAsync(2100));
  expect(await screen.findByText("In progress")).toBeDefined();
  expect(screen.getAllByText("Read claims manual section 9")).toHaveLength(2);

  current = decided;
  await act(() => vi.advanceTimersByTimeAsync(2100));
  expect(
    await screen.findByText("Covered by the trip delay benefit."),
  ).toBeDefined();
  const polls = () =>
    calls.filter((c) => c.path === "/api/claims/CLM-1001").length;
  const after = polls();
  await act(() => vi.advanceTimersByTimeAsync(6000));
  expect(polls()).toBe(after);
});

it("stops waiting for a run that did not start", async () => {
  mockApi({
    ...claimRoutes(claim()),
    "POST /api/claims/CLM-1001/run": refusal("CLM-1001 is not waiting"),
  });
  render(<ClaimPage id="CLM-1001" />);
  fireEvent.click(await screen.findByRole("button", { name: "Run agent" }));
  expect(await screen.findByText(/is not waiting/)).toBeDefined();
});

const awaiting = claim({
  state: "awaiting_sign_off",
  amount_claimed: 1250,
  decision: {
    decision: "approve",
    payout: 1250,
    explanation: "Covered.",
    policy_section: "Policy wording section 7",
  },
});

it("signs off, shows it in progress and then the payment", async () => {
  let current = awaiting;
  const calls = mockApi({
    ...claimRoutes(awaiting),
    "GET /api/claims/CLM-1001": () => current,
    "POST /api/claims/CLM-1001/sign-off": { state: "in_progress" },
  });
  render(<ClaimPage id="CLM-1001" />);
  const button = await screen.findByRole("button", { name: "Sign off" });
  current = { ...awaiting, state: "in_progress", signed_off_by: "HND-01" };
  fireEvent.click(button);
  expect(await screen.findByText("In progress")).toBeDefined();
  expect(screen.queryByRole("button", { name: "Sign off" })).toBeNull();

  current = {
    ...current,
    state: "decided",
    payment: {
      amount: 1250,
      signed_off_by: "HND-01",
      signed_off_at: "2026-12-08T12:00:00+00:00",
    },
  };
  await act(() => vi.advanceTimersByTimeAsync(2100));
  const paid = await screen.findByText(/after sign-off by Dana Whitfield on/);
  expect(paid.textContent).toMatch(/Dec 8, 2026/);
  expect(calls.find((c) => c.path.endsWith("/sign-off"))?.body).toEqual({
    handler_id: "HND-01",
  });
  expect(calls.some((c) => c.path.endsWith("/payment"))).toBe(false);
});

it("shows the reason when a sign-off is refused and lets a handler be chosen", async () => {
  mockApi({
    ...claimRoutes(awaiting),
    "POST /api/claims/CLM-1001/sign-off": refusal("HND-01 cannot sign off"),
  });
  render(<ClaimPage id="CLM-1001" />);
  const picker = await screen.findByLabelText(/Handler/);
  fireEvent.change(picker, { target: { value: "HND-01" } });
  fireEvent.click(screen.getByRole("button", { name: "Sign off" }));
  expect(await screen.findByText(/cannot sign off/)).toBeDefined();
});

it("shows a declined claim without a payout and an error when loading fails", async () => {
  const declined = claim({
    state: "decided",
    decision: {
      decision: "decline",
      payout: 0,
      explanation: "Excluded.",
      policy_section: "Policy wording section 9",
    },
  });
  mockApi(claimRoutes(declined));
  render(<ClaimPage id="CLM-1001" />);
  expect(await screen.findByText("Excluded.")).toBeDefined();
  expect(screen.queryByText(/with a payout of/)).toBeNull();
  cleanup();
  mockApi({});
  render(<ClaimPage id="CLM-9999" />);
  expect(await screen.findByText(/Error/)).toBeDefined();
});
