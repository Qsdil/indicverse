import "./RefHandle.css";

export function RefHandle({ code }: { code: string }) {
  return (
    <span className="ref-handle" translate="no">
      {code}
    </span>
  );
}
