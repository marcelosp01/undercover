import { getInstructions } from "./api";
import { useLoad } from "./useLoad";

export function Instructions() {
  const { data, error } = useLoad(getInstructions, () => false, "instructions");
  if (error) return <p className="alert">{error}</p>;
  if (!data) return <p className="muted">Loading</p>;
  return (
    <>
      <h1>Agent instructions</h1>
      <p className="muted">
        Read only. These are the instructions the agent uses.
      </p>
      <section className="panel">
        <h2>Running the queue</h2>
        <pre>{data.run}</pre>
      </section>
      <section className="panel">
        <h2>Working a claim</h2>
        <pre>{data.claim}</pre>
      </section>
    </>
  );
}
