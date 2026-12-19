import { Outlet } from "react-router";
import { TopBar } from "./components/TopBar";

export function App() {
  return (
    <>
      <TopBar />
      <Outlet />
    </>
  );
}
