import { getLatestRun, listClaims, type ClaimSummary, type Run } from "./api";
import { StateChip } from "./Chip";
import { claimType, formatMoney, STATES, stateLabel } from "./format";
import { RunPanel } from "./RunPanel";
import { useLoad } from "./useLoad";

interface QueueData {
  claims: ClaimSummary[];
  run: Run | null;
}

const load = async (): Promise<QueueData> => {
  const [claims, run] = await Promise.all([listClaims(), getLatestRun()]);
  return { claims, run };
};

const busy = ({ claims, run }: QueueData) =>
  run?.status === "running" || claims.some((c) => c.state === "in_progress");

export function Queue() {
  const { data, error, reload } = useLoad(load, busy, "queue");
  if (error) return <p className="alert">{error}</p>;
  if (!data) return <p className="muted">Loading</p>;
  const { claims, run } = data;
  const count = (state: string) =>
    claims.filter((claim) => claim.state === state).length;

  return (
    <>
      <h1>Claims queue</h1>
      <div className="counts">
        {STATES.map((state) => (
          <div key={state} className={`panel count state-${state}`}>
            <span className="mono big">{count(state)}</span>
            <span>{stateLabel[state]}</span>
          </div>
        ))}
      </div>
      <RunPanel run={run} waiting={count("waiting")} onStarted={reload} />
      <section className="panel table-wrap">
        <table>
          <thead>
            <tr>
              <th>Claim</th>
              <th>Customer</th>
              <th>Type</th>
              <th className="num">Claimed</th>
              <th>State</th>
            </tr>
          </thead>
          <tbody>
            {claims.map((claim) => (
              <tr key={claim.claim_id}>
                <td>
                  <a href={`#/claims/${claim.claim_id}`} className="mono">
                    {claim.claim_id}
                  </a>
                </td>
                <td>{claim.customer_name}</td>
                <td>{claimType(claim.claim_type)}</td>
                <td className="num mono">
                  {formatMoney(claim.amount_claimed)}
                </td>
                <td>
                  <StateChip state={claim.state} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
    </>
  );
}
