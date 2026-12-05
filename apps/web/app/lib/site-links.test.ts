import assert from "node:assert/strict";
import test from "node:test";
import { AUTHOR_GITHUB_URL, AUTHOR_LINKEDIN_URL, PROJECT_REPOSITORY_URL } from "./site-links";

test("footer links are https URLs on the expected hosts", () => {
  assert.equal(new URL(AUTHOR_LINKEDIN_URL).host, "www.linkedin.com");
  assert.equal(new URL(AUTHOR_GITHUB_URL).host, "github.com");
  assert.ok(PROJECT_REPOSITORY_URL.startsWith(`${AUTHOR_GITHUB_URL}/`));
  for (const url of [AUTHOR_LINKEDIN_URL, AUTHOR_GITHUB_URL, PROJECT_REPOSITORY_URL]) {
    assert.equal(new URL(url).protocol, "https:");
  }
});
