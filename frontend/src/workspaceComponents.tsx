import type { ReactNode } from "react";
export function Heading({
  eyebrow,
  title,
  text,
  action,
}: {
  eyebrow: string;
  title: string;
  text: string;
  action?: ReactNode;
}) {
  return (
    <div className="heading">
      <div>
        <div className="eyebrow">{eyebrow}</div>
        <h1>{title}</h1>
        <p>{text}</p>
      </div>
      {action}
    </div>
  );
}
export function Panel({
  children,
  className = "",
}: {
  children: ReactNode;
  className?: string;
}) {
  return <section className={`panel ${className}`}>{children}</section>;
}
export function Banner({
  title,
  text,
  status = "BACKEND STATUS",
}: {
  title: string;
  text: string;
  status?: string;
}) {
  return (
    <div className="banner">
      <span>i</span>
      <div>
        <b>{title}</b>
        <p>{text}</p>
      </div>
      <small>{status}</small>
    </div>
  );
}
