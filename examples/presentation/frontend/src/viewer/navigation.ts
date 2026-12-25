import type { MouseEvent } from "react";

export const urlSelection = () => new URLSearchParams(window.location.search).get("execution");
export const executionLinkId = (id: string) => `execution-link-${id}`;

export function revealSection(id: string) {
  const target = document.getElementById(id);
  for (let disclosure = target?.closest("details"); disclosure; disclosure = disclosure.parentElement?.closest("details")) {
    disclosure.open = true;
  }
  return target;
}

export function followSection(event: MouseEvent<HTMLAnchorElement>) {
  if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  const targetId = event.currentTarget.hash.slice(1);
  if (!targetId) return;
  event.preventDefault();
  const url = new URL(window.location.href);
  url.hash = targetId;
  window.history.replaceState(window.history.state, "", `${url.pathname}${url.search}${url.hash}`);
  const target = revealSection(targetId);
  if (!target) return;
  target.focus({ preventScroll: true });
  target.scrollIntoView({
    block: "start",
    behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth",
  });
}

export function executionUrl(id: string | null) {
  const url = new URL(window.location.href);
  const previousId = url.searchParams.get("execution");
  if (id === null) url.searchParams.delete("execution");
  else url.searchParams.set("execution", id);
  if (previousId !== id) url.hash = "";
  return `${url.pathname}${url.search}${url.hash}`;
}
