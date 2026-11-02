import { useEffect, useState } from "react";
import { ClaimPage } from "./ClaimPage";
import { Instructions } from "./Instructions";
import { Queue } from "./Queue";

const currentHash = () => window.location.hash.replace(/^#/, "") || "/";

function useHash() {
  const [hash, setHash] = useState(currentHash);
  useEffect(() => {
    const update = () => {
      setHash(currentHash());
    };
    window.addEventListener("hashchange", update);
    return () => {
      window.removeEventListener("hashchange", update);
    };
  }, []);
  return hash;
}

export function App() {
  const hash = useHash();
  const claim = /^\/claims\/([\w-]+)$/.exec(hash);

  let page = <Queue />;
  if (claim?.[1]) page = <ClaimPage id={claim[1]} />;
  else if (hash === "/instructions") page = <Instructions />;

  return (
    <>
      <header className="bar">
        <a href="#/" className="brand">
          UnderCover
        </a>
        <span className="tagline">Claims, decided with care</span>
        <nav>
          <a href="#/">Queue</a>
          <a href="#/instructions">Instructions</a>
        </nav>
      </header>
      <main key={hash}>{page}</main>
    </>
  );
}
