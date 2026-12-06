"use strict";

// The popup pairs one attempt URL pattern on one school's Canvas instance (Classic or New Quizzes).
function copyTrapScope(href) {
  const url = new URL(href);
  if (url.protocol !== "https:" || url.port || !url.hostname.endsWith(".instructure.com")) return null;
  const match = /^\/courses\/(\d+)\/quizzes\/(\d+)\/take\/?$/.exec(url.pathname);
  if (match) {
    return { key: "pair:" + url.origin + url.pathname.replace(/\/$/, ""), course: match[1], quiz: match[2] };
  }
  if (/\.quiz-(?:lti|api)-/i.test(url.hostname)) {
    const nq = /^\/(?:taking|quizzes)\/([^/?#]+)/.exec(url.pathname);
    return nq && { key: "pair:" + url.origin + url.pathname.replace(/\/$/, ""), course: "NewQuiz", quiz: nq[1] };
  }
  return null;
}

function copyTrapStem(text) {
  return text.normalize("NFKC").replace(/\s+/gu, " ").trim();
}

async function copyTrapHash(text) {
  const bytes = new TextEncoder().encode(copyTrapStem(text));
  const hash = new Uint8Array(await crypto.subtle.digest("SHA-256", bytes));
  return Array.from(hash, byte => byte.toString(16).padStart(2, "0")).join("");
}
