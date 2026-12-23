import { Outlet } from "react-router";
import { SiteMenu } from "./components/SiteMenu";
import { TopBar } from "./components/TopBar";

export function App() {
  return (
    <>
      <TopBar />
      <SiteMenu />
      <Outlet />
    </>
  );
}
