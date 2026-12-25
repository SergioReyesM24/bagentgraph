import type { ReactNode } from "react";
import styles from "./Disclosure.module.css";

export function Disclosure({ label, children }: { label: ReactNode; children: ReactNode }) {
  return <details className={styles.disclosure}>
    <summary className={styles.summary}>{label}</summary>
    <div className={styles.body}>{children}</div>
  </details>;
}
