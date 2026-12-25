import { useEffect, useState } from "react";
import { api, type Me } from "./api";
import GroupPage from "./group/GroupPage";
import Landing from "./landing/Landing";
import Room from "./room/Room";

export default function App() {
  const code = location.pathname.match(/^\/g\/([\w-]+)$/)?.[1];
  return code ? <GroupPage code={code} /> : <Home />;
}

function Home() {
  const [me, setMe] = useState<Me | null>();
  const [first, setFirst] = useState<string>(); // what was typed on the landing page, sent once inside

  useEffect(() => {
    api.session().then(setMe, () => setMe(null));
  }, []);

  if (me === undefined) return null; // checking the session takes one quick request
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
