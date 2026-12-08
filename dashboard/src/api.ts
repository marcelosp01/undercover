export type ClaimState =
  "waiting" | "in_progress" | "awaiting_sign_off" | "decided" | "needs_handler";

export type TodoStatus = "todo" | "in_progress" | "done" | "left_for_handler";

export interface ClaimSummary {
  claim_id: string;
  customer_id: string;
  customer_name: string;
  claim_type: string;
  summary: string;
  amount_claimed: number;
  state: ClaimState;
  attempts: number;
}

export interface Step {
  id: number;
  kind: "read" | "action";
  text: string;
  at: string;
}

export interface Decision {
  decision: "approve" | "decline" | "refer";
  payout: number;
  explanation: string;
  policy_section: string;
}

export interface Payment {
  amount: number;
  signed_off_by: string | null;
  signed_off_at: string | null;
}

export interface Claim extends ClaimSummary {
  policy_id: string;
  submitted_on: string;
  incident_date: string;
  incident_location: string;
  story: string;
  items: { description: string; category: string; amount: number }[];
  documents: { name: string; type: string; content: string }[];
  decision: Decision | null;
  signed_off_by: string | null;
  payment: Payment | null;
  steps: Step[];
}

export interface Policy {
  policy_id: string;
  plan: string;
  add_ons: string[];
  purchased_on: string;
  trip: {
    destination: string;
    departs_on: string;
    returns_on: string;
    trip_cost: number;
  };
  travelers: string[];
}

export interface Customer {
  customer_id: string;
  name: string;
  customer_since: string;
  previous_claims: {
    claim_id: string;
    filed_on: string;
    claim_type: string;
    summary: string;
    outcome: string;
    amount_paid: number;
  }[];
}

export interface Handler {
  handler_id: string;
  name: string;
  role: string;
  can_approve_over_limit: boolean;
}

export interface Todo {
  text: string;
  status: TodoStatus;
}

export interface Run {
  id: number;
  cap: number;
  status: "running" | "complete" | "incomplete" | "failed";
  summary: string;
  missed: string[];
  todos: Todo[];
}

export interface Instructions {
  run: string;
  claim: string;
}

async function send(
  method: string,
  path: string,
  body?: object,
): Promise<Response> {
  const response = await fetch(path, {
    method,
    headers: { "content-type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!response.ok) {
    const problem = (await response.json()) as { detail: string };
    throw new Error(problem.detail);
  }
  return response;
}

async function get<T>(path: string): Promise<T> {
  const response = await send("GET", path);
  const data: unknown = await response.json();
  return data as T;
}

export const listClaims = () => get<ClaimSummary[]>("/api/claims");
export const getClaim = (id: string) => get<Claim>(`/api/claims/${id}`);
export const getPolicy = (id: string) => get<Policy>(`/api/policies/${id}`);
export const getCustomer = (id: string) =>
  get<Customer>(`/api/customers/${id}`);
export const listHandlers = () => get<Handler[]>("/api/handlers");
export const getInstructions = () => get<Instructions>("/api/instructions");

export async function getLatestRun(): Promise<Run | null> {
  const response = await send("GET", "/api/runs/latest");
  const data: unknown = await response.json();
  return data as Run | null;
}

export async function startRun(cap: number): Promise<void> {
  const created = await send("POST", "/api/runs", { cap });
  const run = (await created.json()) as { id: number };
  await send("POST", `/api/runs/${String(run.id)}/start`);
}

export async function runClaim(id: string): Promise<void> {
  await send("POST", `/api/claims/${id}/run`);
}

export async function signOffAndPay(
  claim: Claim,
  handlerId: string,
): Promise<void> {
  await send("POST", `/api/claims/${claim.claim_id}/sign-off`, {
    handler_id: handlerId,
  });
  await send("POST", `/api/claims/${claim.claim_id}/payment`, {
    amount: claim.decision?.payout ?? 0,
  });
}
