import { useMemo, useRef, useState } from "react";
import {
  getClaim,
  getCustomer,
  getPolicy,
  listHandlers,
  runClaim,
  signOff,
  type Claim,
  type Customer,
  type Handler,
  type Payment,
  type Policy,
} from "./api";
import { StateChip } from "./Chip";
import { claimType, formatMoney, formatTime } from "./format";
import { useLoad } from "./useLoad";

interface Bundle {
  claim: Claim;
  policy: Policy;
  customer: Customer;
  handlers: Handler[];
}

const loadRest = (claim: Claim) =>
  Promise.all([
    getPolicy(claim.policy_id),
    getCustomer(claim.customer_id),
    listHandlers(),
  ]);

// The policy, customer and handlers do not change, so a refresh reads only the claim.
const bundleLoader = (id: string) => {
  let rest: ReturnType<typeof loadRest> | undefined;
  return async (): Promise<Bundle> => {
    const claim = await getClaim(id);
    rest ??= loadRest(claim);
    const [policy, customer, handlers] = await rest;
    return { claim, policy, customer, handlers };
  };
};

function signedOff(
  { signed_off_by, signed_off_at }: Payment,
  handlers: Handler[],
) {
  if (!signed_off_by || !signed_off_at) return "";
  const handler = handlers.find((h) => h.handler_id === signed_off_by);
  return ` after sign-off by ${handler?.name ?? signed_off_by} on ${formatTime(signed_off_at)}`;
}

function Decision({
  claim,
  handlers,
  onSigned,
}: Readonly<{
  claim: Claim;
  handlers: Handler[];
  onSigned: () => void;
}>) {
  const signers = handlers.filter((h) => h.can_approve_over_limit);
  const [handlerId, setHandlerId] = useState(signers[0]?.handler_id ?? "");
  const [error, setError] = useState<string | null>(null);
  const { decision } = claim;
  if (!decision) return null;

  const sign = () => {
    setError(null);
    signOff(claim.claim_id, handlerId).then(onSigned, (problem: unknown) => {
      setError(String(problem));
    });
  };

  return (
    <section className="panel">
      <h2>Decision</h2>
      <p>
        <strong className="mono">{decision.decision}</strong>
        {decision.decision === "approve" ? (
          <>
            {" "}
            with a payout of{" "}
            <span className="mono">{formatMoney(decision.payout)}</span>
          </>
        ) : null}
      </p>
      <p>{decision.explanation}</p>
      <p className="muted">Relied on: {decision.policy_section}</p>
      {claim.payment === null ? null : (
        <p>
          Paid <span className="mono">{formatMoney(claim.payment.amount)}</span>
          {signedOff(claim.payment, handlers)}
        </p>
      )}
      {claim.state === "awaiting_sign_off" ? (
        <div className="row">
          <label>
            Handler{" "}
            <select
              value={handlerId}
              onChange={(event) => {
                setHandlerId(event.target.value);
              }}
            >
              {signers.map((h) => (
                <option key={h.handler_id} value={h.handler_id}>
                  {h.name}
                </option>
              ))}
            </select>
          </label>
          <button type="button" onClick={sign}>
            Sign off
          </button>
        </div>
      ) : null}
      {error ? <p className="alert">{error}</p> : null}
    </section>
  );
}

export function ClaimPage({ id }: Readonly<{ id: string }>) {
  const pending = useRef<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const keepFresh = ({ claim }: Bundle) => {
    if (claim.state !== "waiting") pending.current = null;
    return (
      claim.state === "in_progress" ||
      (claim.state === "waiting" && pending.current === claim.attempts)
    );
  };
  const load = useMemo(() => bundleLoader(id), [id]);
  const { data, error: loadError, reload } = useLoad(load, keepFresh, id);
  if (loadError) return <p className="alert">{loadError}</p>;
  if (!data) return <p className="muted">Loading</p>;
  const { claim, policy, customer, handlers } = data;

  const run = () => {
    setError(null);
    pending.current = claim.attempts;
    runClaim(id).then(reload, (problem: unknown) => {
      pending.current = null;
      setError(String(problem));
    });
  };
  const sectionsRead = claim.steps.filter((step) => step.kind === "read");

  return (
    <>
      <p>
        <a href="#/">Back to the queue</a>
      </p>
      <h1>
        <span className="mono">{claim.claim_id}</span>{" "}
        <StateChip state={claim.state} />
      </h1>
      {claim.state === "waiting" ? (
        <p>
          <button type="button" onClick={run}>
            Run agent
          </button>
        </p>
      ) : null}
      {error ? <p className="alert">{error}</p> : null}
      <section className="panel">
        <h2>{claimType(claim.claim_type)}</h2>
        <p className="muted">
          {claim.customer_name}, incident on {claim.incident_date} in{" "}
          {claim.incident_location}
        </p>
        <p>{claim.story}</p>
        <table>
          <thead>
            <tr>
              <th>Item</th>
              <th>Category</th>
              <th className="num">Amount</th>
            </tr>
          </thead>
          <tbody>
            {claim.items.map((item) => (
              <tr key={item.description}>
                <td>{item.description}</td>
                <td>{item.category}</td>
                <td className="num mono">{formatMoney(item.amount)}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <h3>Documents</h3>
        {claim.documents.map((doc) => (
          <div key={doc.name}>
            <strong>{doc.name}</strong>
            <p>{doc.content}</p>
          </div>
        ))}
      </section>
      <section className="panel">
        <h2>Policy and customer</h2>
        <p>
          <span className="mono">{policy.policy_id}</span>, {policy.plan} plan
          {policy.add_ons.length > 0
            ? ` with ${policy.add_ons.join(", ")}`
            : ""}
          , bought {policy.purchased_on}. Trip to {policy.trip.destination},{" "}
          {policy.trip.departs_on} to {policy.trip.returns_on}.
        </p>
        <h3>Claim history for {customer.name}</h3>
        {customer.previous_claims.length === 0 ? (
          <p className="muted">No earlier claims.</p>
        ) : (
          <ul>
            {customer.previous_claims.map((previous) => (
              <li key={previous.claim_id}>
                <span className="mono">{previous.claim_id}</span>,{" "}
                {previous.filed_on}: {previous.summary} ({previous.outcome})
              </li>
            ))}
          </ul>
        )}
      </section>
      <Decision claim={claim} handlers={handlers} onSigned={reload} />
      <section className="panel">
        <h2>What the agent did</h2>
        {claim.steps.length === 0 ? (
          <p className="muted">Nothing yet.</p>
        ) : (
          <>
            <h3>Sections read</h3>
            {sectionsRead.length === 0 ? (
              <p className="muted">No sections read yet.</p>
            ) : (
              <ul>
                {sectionsRead.map((step) => (
                  <li key={step.id}>{step.text}</li>
                ))}
              </ul>
            )}
            <h3>Steps</h3>
            <ol className="steps">
              {claim.steps.map((step) => (
                <li key={step.id}>{step.text}</li>
              ))}
            </ol>
          </>
        )}
      </section>
    </>
  );
}
