import Link from "next/link";
import Logo from "@/components/Logo";

export default function NotFound() {
  return (
    <main className="ds-wrap" style={{ minHeight: "70vh", display: "grid", placeItems: "center", padding: "4rem 1.25rem", textAlign: "center" }}>
      <div>
        <Logo size={36} />
        <p style={{ fontSize: "4rem", fontWeight: 800, color: "var(--accent)", margin: "1.5rem 0 0", lineHeight: 1 }}>404</p>
        <h1 style={{ fontSize: "1.6rem", fontWeight: 700, margin: "0.5rem 0" }}>This page is not in the lab</h1>
        <p style={{ opacity: 0.75, margin: "0 0 1.5rem" }}>The link may be old or mistyped.</p>
        <Link href="/" className="ds-btn">Back to home</Link>
      </div>
    </main>
  );
}
