import { ReactNode } from "react";

export type Col<T> = { key: string; label: ReactNode; render: (r: T) => ReactNode; right?: boolean; title?: string; sort?: string };

export function Table<T>(p: {
  cols: Col<T>[]; rows: T[]; rowKey: (r: T) => string | number; empty?: ReactNode;
  sort?: { key: string; order: "asc" | "desc" }; onSort?: (k: string) => void; maxHeight?: string;
}) {
  return (
    <div className="table-wrap" style={{ maxHeight: p.maxHeight }}>
      <table className="t">
        <thead>
          <tr>
            {p.cols.map((c) => (
              <th key={c.key} className={c.right ? "r" : ""} title={c.title}
                  onClick={c.sort && p.onSort ? () => p.onSort!(c.sort!) : undefined}
                  style={{ cursor: c.sort && p.onSort ? "pointer" : undefined }}>
                {c.label}{p.sort && c.sort === p.sort.key ? (p.sort.order === "desc" ? " ▾" : " ▴") : ""}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {p.rows.length === 0 && <tr><td colSpan={p.cols.length} className="empty">{p.empty ?? "Nothing yet"}</td></tr>}
          {p.rows.map((r) => (
            <tr key={p.rowKey(r)}>
              {p.cols.map((c) => <td key={c.key} className={c.right ? "r" : ""}>{c.render(r)}</td>)}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
