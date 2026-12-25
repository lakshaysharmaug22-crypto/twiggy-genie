import { useEffect, useState } from "react";
import { api, type Me, message } from "../api";
import Account from "../landing/Account";
import Frame from "../parts/Frame";
import { Wordmark } from "../parts/marks";

/** Where Claude, ChatGPT or Cursor sends its user to log in. Only the Allow button gives the app anything. */
export default function AllowPage({ login }: { login: string }) {
  const [asking, setAsking] = useState<{ app: string; goes_to: string }>();
  const [me, setMe] = useState<Me | null>();
  const [account, setAccount] = useState<"log in" | "sign up">();
  const [busy, setBusy] = useState(false);
  const [over, setOver] = useState("");
  const [problem, setProblem] = useState("");

  useEffect(() => {
    api.whoAsks(login).then(setAsking, (error) => setOver(message(error)));
    api.session().then(setMe, () => setMe(null));
  }, [login]);

  async function answer(with_: Promise<{ go_to: string }>) {
    setBusy(true);
    try {
      location.href = (await with_).go_to;
    } catch (error) {
      setProblem(message(error));
      setBusy(false);
    }
  }

  if (over)
    return (
      <Frame>
        <h1>This login is over</h1>
        <p>{over}</p>
      </Frame>
    );
  if (!asking || me === undefined)
    return (
      <Frame>
        <p className="thinking" role="status">
          One moment
        </p>
      </Frame>
    );

  return (
    <Frame>
      <Wordmark />
      <h1>{asking.app} wants to order food for you</h1>
      <ul className="can-do">
        <li>It can search, fill your cart and place orders. It is told to show you the bill and wait for your yes.</li>
        <li>Your diet, allergies and budget apply there too.</li>
        <li>It can&rsquo;t change your address, profile or password.</li>
      </ul>
      {me ? (
        <>
          <button className="primary" disabled={busy} onClick={() => answer(api.allowApp(login))}>
            Allow as {me.name}
          </button>
          <button className="link" onClick={() => api.logOut().finally(() => setMe(null))}>
            Use another account
          </button>
        </>
      ) : (
        <>
          <button className="primary" onClick={() => setAccount("log in")}>
            Log in
          </button>
          <button className="outline" onClick={() => setAccount("sign up")}>
            Sign up
          </button>
          <button
            className="link"
            onClick={() => api.demo().then(setMe, (error) => setProblem(message(error)))}
          >
            Just try it with a demo account
          </button>
        </>
      )}
      <button className="link" disabled={busy} onClick={() => answer(api.denyApp(login))}>
        No, go back
      </button>
      <p className="form-lead">Your answer goes to {asking.goes_to}. If you did not come from there, press No.</p>
      <p className="form-problem" role="alert">
        {problem}
      </p>
      {account && (
        <Account
          start={account}
          onClose={() => setAccount(undefined)}
          onEnter={(user) => {
            setAccount(undefined);
            setMe(user);
          }}
        />
      )}
    </Frame>
  );
}
