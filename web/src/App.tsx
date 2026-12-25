import { lazy, Suspense, useEffect, useState } from "react";
import AllowPage from "./allow/AllowPage";
import { api, type Me } from "./api";
import GroupPage from "./group/GroupPage";
import Landing from "./landing/Landing";
import { Leaf, Wordmark } from "./parts/marks";
import Room from "./room/Room";

// Loaded only when somebody opens it, because it carries the results of every eval run.
const Proof = lazy(() => import("./proof/Proof"));

// The server may have been asleep, and then its first answer takes a few seconds. This note on the device tells which
// page to show until it comes. It holds no secret: the session itself is a cookie that scripts cannot read.
const SIGNED_IN = "twiggy-signed-in";

function wasSignedIn(): boolean {
  try {
    return localStorage.getItem(SIGNED_IN) === "yes";
  } catch {
    return false; // storage is switched off
  }
}

function noteSignedIn(yes: boolean) {
  try {
    if (yes) localStorage.setItem(SIGNED_IN, "yes");
    else localStorage.removeItem(SIGNED_IN);
  } catch {
    // then the next visit starts on the landing page
  }
}

export default function App() {
  const [, page, id] = location.pathname.match(/^\/(g|allow)\/([\w-]+)$/) ?? [];
  if (location.pathname === "/proof")
    return (
      <Suspense>
        <Proof />
      </Suspense>
    );
  if (page === "g") return <GroupPage code={id} />;
  if (page === "allow") return <AllowPage login={id} />;
  return <Home />;
}

function Home() {
  const [me, setMe] = useState<Me | null | undefined>(() => (wasSignedIn() ? undefined : null));
  const [first, setFirst] = useState<string>(); // what was typed on the landing page, sent once inside

  useEffect(() => {
    // Whoever pressed "Ask Genie" before this answer came is signed in by now, and stays so.
    const settle = (user: Me | null) => setMe((now) => now || user);
    api.session().then(settle, () => settle(null));
  }, []);

  useEffect(() => {
    if (me !== undefined) noteSignedIn(Boolean(me));
  }, [me]);

  if (me === undefined) return <Opening />;
  if (me === null)
    return (
      <Landing
        onEnter={(user, message) => {
          setFirst(message);
          setMe(user);
        }}
      />
    );
  return (
    <Room
      me={me}
      first={first}
      onMe={setMe}
      onLogOut={() => {
        setFirst(undefined);
        api.logOut().finally(() => setMe(null));
      }}
    />
  );
}

/** What someone who was signed in sees until the server has answered. */
function Opening() {
  return (
    <div className="room">
      <header className="room-top">
        <Wordmark />
      </header>
      <main className="talk">
        <p className="thinking opening" role="status">
          Opening your chat
        </p>
      </main>
      <aside className="side">
        <Leaf />
      </aside>
    </div>
  );
}
