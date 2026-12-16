import { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import { session } from "./api";
import "./styles.css";

function Root() {
  const [state, setState] = useState<"loading" | "waiting" | "in">("loading");
  useEffect(() => {
    let timer = 0;
    // no session: go straight to the identity server's form. While it is still starting, wait and retry.
    const signIn = async () => {
      const r = await fetch("/api/auth/login", { redirect: "manual" }).catch(() => null);
      if (r?.type === "opaqueredirect") { window.location.replace("/api/auth/login"); return; }
      setState("waiting");
      timer = window.setTimeout(signIn, 3000);
    };
    fetch("/api/auth/me").then(async (r) => {
      if (!r.ok) { signIn(); return; }
      const me = await r.json();
      if (me.auth) Object.assign(session, { role: me.role, actor: me.username, name: me.name, auth: true });
      setState("in");
    }).catch(signIn);
    return () => window.clearTimeout(timer);
  }, []);
  if (state === "loading") return null;
  if (state === "in") return <App />;
  return <p className="muted" style={{ textAlign: "center", marginTop: "40vh" }}>Giriş sunucusu hazırlanıyor, birazdan açılacak…</p>;
}

createRoot(document.getElementById("root")!).render(<Root />);
