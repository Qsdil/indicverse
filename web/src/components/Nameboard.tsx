import type { Nameboard as NameboardText, UiLanguage } from "../api/types";
import "./Nameboard.css";

interface NameboardProps {
  board: NameboardText;
  lang: UiLanguage;
  variant: "filled" | "outline" | "grey";
}

// The lines are spans, so that a heading can contain the board.
export function Nameboard({ board, lang, variant }: NameboardProps) {
  return (
    <span className={`nameboard nameboard-${variant}`} translate="no">
      <span className="nameboard-dev" lang="sa">
        {board.dev}
      </span>{" "}
      <span className="nameboard-iast" lang="sa-Latn">
        {board.iast}
      </span>{" "}
      <span className="nameboard-local" lang={lang}>
        {board[lang]}
      </span>
    </span>
  );
}
