import { createHash } from "node:crypto";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { spawnSync } from "node:child_process";
import YAML from "yaml";
import {
  effectivePolicy,
  isCanonicalArtifactPath,
  type FullSha,
  type RepositoryPath,
  type Sha256Digest,
  type SkillOrigin,
  type UpstreamArtifact,
  type UpstreamManifest,
  type UpstreamPolicy,
  type UpstreamSource,
} from "./upstream-manifest";
import { noninteractiveGitEnv } from "./git-env";
import { isPrivateSupportName, isUnownedSupportName } from "./support-files";

export { isCanonicalArtifactPath };

export interface TreeEntry {
  path: string;
  mode: "100644" | "100755";
  bytes: Buffer;
}

export type SyncConclusion =
  | "no-changes"
  | "update-available"
  | "updated"
  | "conflict"
  | "license-changed"
  | "validation-failed";

export interface ArtifactReport {
  artifact: string;
  source: string;
  old_sha: FullSha | null;
  checked_sha: FullSha;
  candidate_sha: FullSha | null;
  conclusion: SyncConclusion;
  changed_paths: readonly string[];
  license: { expected: string; actual: string | null; status: "unchanged" | "changed" | "missing" };
  patch: {
    digest: "verified" | "not-checked";
    base: "applied" | "blocked" | "not-checked";
    candidate: "applied" | "conflict" | "not-checked";
  };
  verification: readonly string[];
}

export interface AdaptedReview {
  skill: string;
  source: string;
  conclusion: "review-due";
  evidence_sha: FullSha;
  candidate_sha: FullSha;
  /** `evidence_sha..candidate_sha`, the range a maintainer diffs. */
  range: string;
  changed_paths: readonly string[];
}

export interface SyncReport {
  schema_version: 1;
  mode: "offline" | "check" | "update";
  artifacts: readonly ArtifactReport[];
  /** Present on online checks. Adapted rows whose watched paths moved since `evidence_sha`. */
  reviews?: readonly AdaptedReview[];
}

export interface UpdateOptions {
  verify?: (root: string) => readonly string[];
}

export class SyncError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "SyncError";
  }
}

function run(command: string, args: readonly string[], cwd?: string): Buffer {
  const result = spawnSync(command, [...args], { cwd, encoding: null, stdio: ["ignore", "pipe", "pipe"], env: noninteractiveGitEnv() });
  if (result.status !== 0) {
    const stderr = result.stderr?.toString("utf8").trim();
    throw new SyncError(`${command} ${args.join(" ")} failed${stderr ? `: ${stderr}` : ""}`);
  }
  return result.stdout ?? Buffer.alloc(0);
}

function runText(command: string, args: readonly string[], cwd?: string): string {
  return run(command, args, cwd).toString("utf8").trim();
}

export function lockEntries(entries: readonly TreeEntry[], artifact: UpstreamArtifact): TreeEntry[] {
  if (artifact.localOnly.length === 0) return [...entries];
  return entries.filter((entry) =>
    !artifact.localOnly.some((pattern) => matchesPattern(entry.path, pattern)));
}

export function matchesPattern(candidate: string, pattern: string): boolean {
  if (pattern === "**") return true;
  if (pattern.endsWith("/**")) {
    const prefix = pattern.slice(0, -3);
    return candidate === prefix || candidate.startsWith(`${prefix}/`);
  }
  if (pattern.endsWith("/**/*") || pattern.endsWith("/**/**")) {
    return matchesPattern(candidate, `${pattern.slice(0, pattern.indexOf("/**"))}/**`);
  }
  if (pattern.startsWith("**/")) return candidate === pattern.slice(3) || candidate.endsWith(`/${pattern.slice(3)}`);
  return candidate === pattern;
}

function selected(candidate: string, artifact: UpstreamArtifact): boolean {
  return artifact.include.some((pattern) => matchesPattern(candidate, pattern)) &&
    !artifact.exclude.some((pattern) => matchesPattern(candidate, pattern));
}

function isGenerated(pathname: string, bytes: Buffer): boolean {
  if (/\.(?:min\.(?:js|css)|map)$/i.test(pathname)) return true;
  const head = bytes.subarray(0, Math.min(bytes.length, 512)).toString("utf8");
  return /(?:@generated|generated file|do not edit)/i.test(head);
}

function validateEntries(
  entries: readonly TreeEntry[],
  policy: UpstreamPolicy,
  label: string,
): void {
  let total = 0;
  const paths = new Set<string>();
  for (const entry of entries) {
    if (paths.has(entry.path)) throw new SyncError(`${label}: duplicate path '${entry.path}'`);
    paths.add(entry.path);
    if (entry.bytes.length > policy.maximumFileBytes) {
      throw new SyncError(`${label}: '${entry.path}' exceeds maximum_file_bytes`);
    }
    total += entry.bytes.length;
    if (!policy.allowBinary && entry.bytes.includes(0)) {
      throw new SyncError(`${label}: binary file '${entry.path}' is not allowed`);
    }
    if (!policy.allowGenerated && isGenerated(entry.path, entry.bytes)) {
      throw new SyncError(`${label}: generated file '${entry.path}' is not allowed`);
    }
  }
  if (total > policy.maximumArtifactBytes) {
    throw new SyncError(`${label}: selected files exceed maximum_artifact_bytes`);
  }
}

export function digestTree(entries: readonly TreeEntry[]): Sha256Digest {
  const hash = createHash("sha256");
  for (const entry of [...entries].sort((a, b) => a.path.localeCompare(b.path))) {
    hash.update(entry.path);
    hash.update("\0");
    hash.update(entry.mode);
    hash.update("\0");
    hash.update(String(entry.bytes.length));
    hash.update("\0");
    hash.update(entry.bytes);
  }
  return `sha256:${hash.digest("hex")}` as Sha256Digest;
}

function parseGitTreeLine(line: string, root: string): { mode: string; object: string; path: string } {
  const match = /^(\d{6}) blob ([0-9a-f]{40})\t(.+)$/.exec(line);
  if (!match) throw new SyncError(`unexpected git tree entry: ${JSON.stringify(line)}`);
  const relative = root === "." ? match[3] : match[3].slice(root.length + 1);
  if (match[1] === "120000") throw new SyncError(`symlink '${relative}' is not allowed`);
  if (match[1] !== "100644" && match[1] !== "100755") {
    throw new SyncError(`unexpected file mode '${match[1]}' for '${relative}'`);
  }
  return { mode: match[1], object: match[2], path: relative };
}

export function readGitSelection(
  gitDirectory: string,
  revision: FullSha,
  artifact: UpstreamArtifact,
  manifest: UpstreamManifest,
): readonly TreeEntry[] {
  const root = artifact.upstreamPath;
  const output = run("git", ["--git-dir", gitDirectory, "ls-tree", "-r", "-z", revision, "--", root]);
  const lines = output.toString("utf8").split("\0").filter(Boolean);
  const entries = lines
    .map((line) => parseGitTreeLine(line, root))
    .filter((entry) => selected(entry.path, artifact))
    .map((entry) => ({
      path: entry.path,
      mode: entry.mode as TreeEntry["mode"],
      bytes: run("git", ["--git-dir", gitDirectory, "cat-file", "blob", entry.object]),
    }))
    .sort((a, b) => a.path.localeCompare(b.path));
  if (entries.length === 0) throw new SyncError(`${artifact.id}: include rules selected no files`);
  validateEntries(entries, effectivePolicy(manifest, artifact), `${artifact.id}@${revision}`);
  return entries;
}

export function mapPath(candidate: string, mappings: Readonly<Record<string, string>>): string {
  if (mappings[candidate]) return mappings[candidate];
  const prefix = Object.keys(mappings)
    .filter((key) => key.endsWith("/") && candidate.startsWith(key))
    .sort((a, b) => b.length - a.length)[0];
  return prefix ? `${mappings[prefix]}${candidate.slice(prefix.length)}` : candidate;
}

function injectPreamble(bytes: Buffer, marker: string, artifact: string): Buffer {
  const content = bytes.toString("utf8");
  if (!content.startsWith("---\n")) throw new SyncError(`${artifact}: SKILL.md has no frontmatter`);
  const end = content.indexOf("\n---\n", 4);
  if (end === -1) throw new SyncError(`${artifact}: SKILL.md frontmatter is not closed`);
  const insertion = end + 5;
  return Buffer.from(`${content.slice(0, insertion)}\n${marker}\n${content.slice(insertion)}`, "utf8");
}

function applyTransform(
  transformed: TreeEntry[],
  transform: UpstreamArtifact["transforms"][number],
  artifactId: string,
): void {
  if (transform.kind === "rename-skill") {
    for (const entry of transformed) {
      if (entry.path !== "SKILL.md.tmpl") continue;
      const content = entry.bytes.toString("utf8");
      if (!content.includes(transform.from)) {
        throw new SyncError(`${artifactId}: rename source '${transform.from}' was not found`);
      }
      entry.bytes = Buffer.from(content.split(transform.from).join(transform.to), "utf8");
    }
    return;
  }
  if (transform.kind === "inject-preamble") {
    const skill = transformed.find((entry) => entry.path === "SKILL.md.tmpl");
    if (!skill) throw new SyncError(`${artifactId}: inject-preamble requires mapped SKILL.md.tmpl`);
    skill.bytes = injectPreamble(skill.bytes, transform.marker, artifactId);
    return;
  }
  if (transform.kind === "replace-literal") {
    if (!isCanonicalArtifactPath(transform.path)) {
      throw new SyncError(`${artifactId}: replace-literal path '${transform.path}' is outside canonical template content`);
    }
    const target = transformed.find((entry) => entry.path === transform.path);
    if (!target) {
      throw new SyncError(`${artifactId}: replace-literal path '${transform.path}' was not found`);
    }
    const content = target.bytes.toString("utf8");
    const occurrences = content.split(transform.from).length - 1;
    if (occurrences < transform.minimumOccurrences) {
      throw new SyncError(
        `${artifactId}: replace-literal '${transform.from}' found ${occurrences} time(s) in '${transform.path}', expected at least ${transform.minimumOccurrences}`,
      );
    }
    target.bytes = Buffer.from(content.split(transform.from).join(transform.to), "utf8");
    return;
  }
  const exhaustive: never = transform;
  throw new SyncError(`${artifactId}: unsupported transform '${String(exhaustive)}'`);
}

export function transformSelection(
  entries: readonly TreeEntry[],
  artifact: UpstreamArtifact,
): readonly TreeEntry[] {
  const transformed = entries.map((entry) => ({ ...entry, path: mapPath(entry.path, artifact.pathMap) }));
  for (const transform of artifact.transforms) {
    applyTransform(transformed, transform, artifact.id);
  }
  const paths = transformed.map((entry) => entry.path);
  if (new Set(paths).size !== paths.length) throw new SyncError(`${artifact.id}: path_map creates duplicate paths`);
  for (const candidate of paths) {
    if (!isCanonicalArtifactPath(candidate)) {
      throw new SyncError(`${artifact.id}: transformed path '${candidate}' is outside canonical template content`);
    }
  }
  return transformed.sort((a, b) => a.path.localeCompare(b.path));
}

function skipLocalEntry(name: string, prefix: string): boolean {
  if (isPrivateSupportName(name)) {
    throw new SyncError(`Move private file '${path.posix.join(prefix, name)}' outside the skill before syncing`);
  }
  return isUnownedSupportName(name);
}

export function walkLocal(directory: string, prefix = ""): TreeEntry[] {
  const entries: TreeEntry[] = [];
  for (const item of fs.readdirSync(directory, { withFileTypes: true }).sort((a, b) => a.name.localeCompare(b.name))) {
    if (skipLocalEntry(item.name, prefix)) continue;
    const absolute = path.join(directory, item.name);
    const relative = prefix ? `${prefix}/${item.name}` : item.name;
    const stat = fs.lstatSync(absolute);
    if (stat.isSymbolicLink()) throw new SyncError(`local artifact contains symlink '${relative}'`);
    if (stat.isDirectory()) entries.push(...walkLocal(absolute, relative));
    else if (stat.isFile() && relative !== "SKILL.md") {
      if (!isCanonicalArtifactPath(relative)) {
        throw new SyncError(`local artifact path '${relative}' is outside canonical template content`);
      }
      entries.push({ path: relative, mode: stat.mode & 0o111 ? "100755" : "100644", bytes: fs.readFileSync(absolute) });
    } else if (!stat.isFile()) {
      throw new SyncError(`local artifact contains unexpected file type '${relative}'`);
    }
  }
  return entries;
}

function safeAbsolute(root: string, repositoryPath: string): string {
  const resolvedRoot = path.resolve(root);
  const absolute = path.resolve(resolvedRoot, repositoryPath);
  if (!absolute.startsWith(`${resolvedRoot}${path.sep}`)) {
    throw new SyncError(`path escapes repository: '${repositoryPath}'`);
  }
  return absolute;
}

export function patchEntries(root: string, artifact: UpstreamArtifact): TreeEntry[] {
  return artifact.patches.map((patchPath) => {
    const absolute = safeAbsolute(root, patchPath);
    const stat = fs.lstatSync(absolute);
    if (stat.isSymbolicLink() || !stat.isFile()) throw new SyncError(`${patchPath}: patch must be a regular file`);
    const bytes = fs.readFileSync(absolute);
    const content = bytes.toString("utf8");
    if (content.includes("GIT binary patch") || content.includes("Binary files ")) {
      throw new SyncError(`${patchPath}: binary patches are not allowed`);
    }
    for (const line of content.split("\n")) {
      const diffHeader = /^diff --git a\/(.+) b\/(.+)$/.exec(line);
      if (diffHeader) {
        for (const candidate of diffHeader.slice(1)) {
          if (path.posix.isAbsolute(candidate) || candidate.split("/").some((part) => part === ".." || part === "")) {
            throw new SyncError(`${patchPath}: unsafe patch path '${candidate}'`);
          }
          if (!isCanonicalArtifactPath(candidate)) {
            throw new SyncError(`${patchPath}: patch path '${candidate}' is outside canonical template content`);
          }
        }
      }
      const match = /^(?:---|\+\+\+) (?:[ab]\/)?(.+)$/.exec(line);
      if (!match || match[1] === "/dev/null") continue;
      const candidate = match[1];
      if (path.posix.isAbsolute(candidate) || candidate.split("/").some((part) => part === ".." || part === "")) {
        throw new SyncError(`${patchPath}: unsafe patch path '${candidate}'`);
      }
      if (!isCanonicalArtifactPath(candidate)) {
        throw new SyncError(`${patchPath}: patch path '${candidate}' is outside canonical template content`);
      }
    }
    return { path: patchPath, mode: stat.mode & 0o111 ? "100755" : "100644", bytes };
  });
}

export function writeEntries(directory: string, entries: readonly TreeEntry[]): void {
  for (const entry of entries) {
    const absolute = safeAbsolute(directory, entry.path);
    fs.mkdirSync(path.dirname(absolute), { recursive: true });
    fs.writeFileSync(absolute, entry.bytes, { mode: entry.mode === "100755" ? 0o755 : 0o644 });
  }
}

function applyPatches(directory: string, root: string, artifact: UpstreamArtifact): void {
  for (const patchPath of artifact.patches) {
    const absolute = safeAbsolute(root, patchPath);
    run("git", ["apply", "--check", absolute], directory);
    run("git", ["apply", absolute], directory);
  }
}

function replayPatches(
  root: string,
  artifact: UpstreamArtifact,
  entries: readonly TreeEntry[],
): readonly TreeEntry[] {
  const temporary = fs.mkdtempSync(path.join(os.tmpdir(), "trove-replay-"));
  try {
    writeEntries(temporary, transformSelection(entries, artifact));
    applyPatches(temporary, root, artifact);
    return walkLocal(temporary);
  } finally {
    fs.rmSync(temporary, { recursive: true, force: true });
  }
}

function changedPaths(before: readonly TreeEntry[], after: readonly TreeEntry[]): readonly string[] {
  const oldEntries = new Map(before.map((entry) => [entry.path, entry]));
  const newEntries = new Map(after.map((entry) => [entry.path, entry]));
  return [...new Set([...oldEntries.keys(), ...newEntries.keys()])]
    .filter((pathname) => {
      const oldEntry = oldEntries.get(pathname);
      const newEntry = newEntries.get(pathname);
      return !oldEntry || !newEntry || oldEntry.mode !== newEntry.mode || !oldEntry.bytes.equals(newEntry.bytes);
    })
    .sort();
}

/**
 * The license a commit declares. A source that pins `evidence_digest` keeps its
 * license in a file outside the selected tree, so that file is read at the
 * commit and must match the pin byte for byte. Otherwise the license is the
 * `license:` field of the selected SKILL.md frontmatter.
 */
function licenseExpression(
  source: UpstreamSource,
  gitDirectory: string,
  revision: FullSha,
  entries: readonly TreeEntry[],
): string | null {
  const pinned = source.license.evidenceDigest;
  if (pinned === undefined) return frontmatterLicense(entries);
  const blob = spawnSync(
    "git",
    ["--git-dir", gitDirectory, "cat-file", "blob", `${revision}:${source.license.evidence}`],
    { encoding: null, env: noninteractiveGitEnv() },
  );
  if (blob.status !== 0) return null;
  const digest = `sha256:${createHash("sha256").update(blob.stdout).digest("hex")}`;
  return digest === pinned ? source.license.expression : `${source.license.evidence} changed (${digest})`;
}

function frontmatterLicense(entries: readonly TreeEntry[]): string | null {
  const skill = entries.find((entry) => entry.path === "SKILL.md");
  if (!skill) return null;
  const content = skill.bytes.toString("utf8");
  if (!content.startsWith("---\n")) return null;
  // Match the closing delimiter exactly, as injectPreamble does: a body line
  // like `----` or `--- note` would otherwise truncate the frontmatter and
  // feed a fragment to YAML.parse.
  const end = content.indexOf("\n---\n", 4);
  if (end === -1) return null;
  let parsed: unknown;
  try {
    parsed = YAML.parse(content.slice(4, end)) as unknown;
  } catch {
    // Unparseable frontmatter carries no license we can trust; the caller
    // reports that as `missing` rather than crashing the scheduled check.
    return null;
  }
  if (parsed === null || typeof parsed !== "object" || Array.isArray(parsed)) return null;
  const value = (parsed as Record<string, unknown>).license;
  return typeof value === "string" ? value : null;
}

function verifyLocalLock(
  root: string,
  manifest: UpstreamManifest,
  source: UpstreamSource,
  artifact: UpstreamArtifact,
): ArtifactReport {
  if (artifact.status !== "active") {
    return {
      artifact: artifact.id,
      source: source.id,
      old_sha: null,
      checked_sha: artifact.checkedSha,
      candidate_sha: null,
      conclusion: "validation-failed",
      changed_paths: [],
      license: { expected: source.license.expression, actual: null, status: "missing" },
      patch: { digest: "not-checked", base: "blocked", candidate: "not-checked" },
      verification: ["manifest", "blocked-unproven-base"],
    };
  }
  const localDirectory = safeAbsolute(root, artifact.localPath);
  const walked = walkLocal(localDirectory);
  validateEntries(walked, effectivePolicy(manifest, artifact), artifact.localPath);
  const local = lockEntries(walked, artifact);
  if (digestTree(local) !== artifact.localTreeDigest) {
    throw new SyncError(`${artifact.id}: local tree digest does not match manifest`);
  }
  const patches = patchEntries(root, artifact);
  if (digestTree(patches) !== artifact.patchDigest) {
    throw new SyncError(`${artifact.id}: patch digest does not match manifest`);
  }
  return {
    artifact: artifact.id,
    source: source.id,
    old_sha: artifact.baseSha,
    checked_sha: artifact.checkedSha,
    candidate_sha: null,
    conclusion: artifact.baseSha === artifact.checkedSha ? "no-changes" : "update-available",
    changed_paths: [],
    license: { expected: source.license.expression, actual: source.license.expression, status: "unchanged" },
    patch: { digest: "verified", base: "not-checked", candidate: "not-checked" },
    verification: ["manifest", "inventory", "local-tree-digest", "patch-digest", "path-safety", "file-limits"],
  };
}

export function checkOffline(root: string, manifest: UpstreamManifest): SyncReport {
  return {
    schema_version: 1,
    mode: "offline",
    artifacts: manifest.sources.flatMap((source) =>
      source.artifacts.map((artifact) => verifyLocalLock(root, manifest, source, artifact))),
  };
}

interface PreparedRemote {
  gitDirectory: string;
  candidate: FullSha;
  cleanup: () => void;
}

function prepareRemote(
  source: UpstreamSource,
  extraRevisions: readonly FullSha[] = [],
): PreparedRemote {
  const temporary = fs.mkdtempSync(path.join(os.tmpdir(), "trove-upstream-check-"));
  const gitDirectory = path.join(temporary, "repo.git");
  try {
    run("git", ["init", "--bare", "--quiet", gitDirectory]);
    run("git", ["--git-dir", gitDirectory, "remote", "add", "origin", source.repository]);
    run("git", ["--git-dir", gitDirectory, "fetch", "--quiet", "--no-tags", "--depth=1", "origin", source.ref]);
    const candidate = run("git", ["--git-dir", gitDirectory, "rev-parse", "FETCH_HEAD^{commit}"])
      .toString("utf8").trim() as FullSha;
    if (!/^[0-9a-f]{40}$/.test(candidate)) throw new SyncError(`${source.id}: ref did not resolve to a full SHA`);
    for (const revision of extraRevisions) {
      if (revision === candidate) continue;
      ensureRevision(gitDirectory, source, revision);
    }
    return { gitDirectory, candidate, cleanup: () => fs.rmSync(temporary, { recursive: true, force: true }) };
  } catch (error) {
    fs.rmSync(temporary, { recursive: true, force: true });
    throw error;
  }
}

function hasCommit(gitDirectory: string, revision: FullSha): boolean {
  const result = spawnSync(
    "git",
    ["--git-dir", gitDirectory, "cat-file", "-t", revision],
    { encoding: "utf8", stdio: ["ignore", "pipe", "pipe"] },
  );
  return result.status === 0 && result.stdout.trim() === "commit";
}

/**
 * A depth-1 fetch of `ref` does not contain older evidence commits. Fetch the
 * evidence sha at depth 1 — enough for a tree read or a two-tree diff — and
 * fall back to an unshallow only when the server refuses a fetch by sha.
 */
function ensureRevision(gitDirectory: string, source: UpstreamSource, revision: FullSha): void {
  if (hasCommit(gitDirectory, revision)) return;
  const fetched = spawnSync(
    "git",
    ["--git-dir", gitDirectory, "fetch", "--quiet", "--no-tags", "--depth=1", "origin", revision],
    { encoding: "utf8", stdio: ["ignore", "pipe", "pipe"], env: noninteractiveGitEnv() },
  );
  if (fetched.status === 0 && hasCommit(gitDirectory, revision)) return;
  run("git", ["--git-dir", gitDirectory, "fetch", "--quiet", "--no-tags", "--unshallow", "origin", source.ref]);
  if (!hasCommit(gitDirectory, revision)) {
    throw new SyncError(`${source.id}: evidence commit ${revision} is not reachable from ${source.ref}`);
  }
}

function pathTouches(changed: string, watched: RepositoryPath): boolean {
  if (watched === ".") return true;
  return changed === watched || changed.startsWith(`${watched}/`);
}

function commitsTouching(
  gitDirectory: string,
  evidence: FullSha,
  candidate: FullSha,
  watched: readonly RepositoryPath[],
): readonly string[] {
  if (evidence === candidate || watched.length === 0) return [];
  const output = run(
    "git",
    ["--git-dir", gitDirectory, "diff", "--name-only", "-z", evidence, candidate],
  ).toString("utf8");
  return output.split("\0").filter(Boolean)
    .filter((changed) => watched.some((entry) => pathTouches(changed, entry)))
    .sort();
}

/**
 * Adapted rows of `source` that no artifact owns. An artifact reports its own
 * drift against `base_sha`, and `--update` never advances the row's
 * `evidence_sha`, so reviewing a row an artifact already vendors would report
 * it as due forever, alongside the artifact's own report.
 */
function unvendoredAdaptedSkills(
  manifest: UpstreamManifest,
  source: UpstreamSource,
): Extract<SkillOrigin, { origin: "adapted" }>[] {
  const vendored = new Set(source.artifacts.map((artifact) => artifact.localPath));
  return manifest.skills.filter(
    (skill): skill is Extract<SkillOrigin, { origin: "adapted" }> =>
      skill.origin === "adapted" && skill.sourceId === source.id && !vendored.has(skill.localPath),
  );
}

function reviewAdapted(
  source: UpstreamSource,
  adapted: readonly Extract<SkillOrigin, { origin: "adapted" }>[],
  remote: PreparedRemote,
): readonly AdaptedReview[] {
  const reviews: AdaptedReview[] = [];
  for (const skill of adapted) {
    const changed = commitsTouching(remote.gitDirectory, skill.evidenceSha, remote.candidate, skill.upstreamPaths);
    if (changed.length === 0) continue;
    reviews.push({
      skill: skill.localPath,
      source: source.id,
      conclusion: "review-due",
      evidence_sha: skill.evidenceSha,
      candidate_sha: remote.candidate,
      range: `${skill.evidenceSha}..${remote.candidate}`,
      changed_paths: changed,
    });
  }
  return reviews;
}

function checkOnlineArtifact(
  root: string,
  manifest: UpstreamManifest,
  source: UpstreamSource,
  artifact: UpstreamArtifact,
  remote?: PreparedRemote,
): ArtifactReport {
  const offline = verifyLocalLock(root, manifest, source, artifact);
  if (artifact.status !== "active") return offline;
  const owned = remote ? null : prepareRemote(source, [artifact.baseSha]);
  const prepared = remote ?? owned;
  if (!prepared) return offline;
  try {
    const base = readGitSelection(prepared.gitDirectory, artifact.baseSha, artifact, manifest);
    if (digestTree(base) !== artifact.baseTreeDigest) {
      throw new SyncError(`${artifact.id}: base tree digest does not match manifest`);
    }
    const actualLicense = licenseExpression(source, prepared.gitDirectory, artifact.baseSha, base);
    if (actualLicense !== source.license.expression) {
      return {
        ...offline,
        candidate_sha: prepared.candidate,
        conclusion: "license-changed",
        license: {
          expected: source.license.expression,
          actual: actualLicense,
          status: actualLicense === null ? "missing" : "changed",
        },
      };
    }

    const reconstructed = lockEntries(replayPatches(root, artifact, base), artifact);
    const local = lockEntries(walkLocal(safeAbsolute(root, artifact.localPath)), artifact);
    const mismatch = changedPaths(reconstructed, local);
    if (mismatch.length) {
      throw new SyncError(`${artifact.id}: reconstructed base differs from local tree: ${mismatch.join(", ")}`);
    }

    let candidate: readonly TreeEntry[];
    try {
      candidate = readGitSelection(prepared.gitDirectory, prepared.candidate, artifact, manifest);
    } catch (error) {
      return {
        ...offline,
        candidate_sha: prepared.candidate,
        conclusion: "validation-failed",
        patch: { ...offline.patch, base: "applied" },
        verification: [...offline.verification, `candidate-validation:${(error as Error).message}`],
      };
    }
    const candidateLicense = licenseExpression(source, prepared.gitDirectory, prepared.candidate, candidate);
    if (candidateLicense !== source.license.expression) {
      return {
        ...offline,
        candidate_sha: prepared.candidate,
        conclusion: "license-changed",
        changed_paths: changedPaths(base, candidate),
        license: {
          expected: source.license.expression,
          actual: candidateLicense,
          status: candidateLicense === null ? "missing" : "changed",
        },
        patch: { ...offline.patch, base: "applied" },
      };
    }
    const differences = changedPaths(base, candidate);
    const checked = [...offline.verification, "base-tree-digest", "reconstruction", "candidate-selection", "license"];
    const license = { expected: source.license.expression, actual: candidateLicense, status: "unchanged" as const };
    if (differences.length === 0) {
      return {
        ...offline,
        candidate_sha: prepared.candidate,
        conclusion: "no-changes",
        changed_paths: differences,
        license,
        patch: { ...offline.patch, base: "applied" },
        verification: checked,
      };
    }
    // Same gate as update mode, so update-available means an update would apply.
    const gate = gateCandidate(root, manifest, artifact, base, candidate);
    return {
      ...offline,
      candidate_sha: prepared.candidate,
      conclusion: gate.ok ? "update-available" : "conflict",
      changed_paths: differences,
      license,
      patch: { ...offline.patch, base: "applied", candidate: gate.ok ? "applied" : "conflict" },
      verification: [...checked, gate.ok ? "candidate-patch" : gate.failure],
    };
  } finally {
    owned?.cleanup();
  }
}

export function checkOnline(root: string, manifest: UpstreamManifest): SyncReport {
  const reviews: AdaptedReview[] = [];
  const artifacts: ArtifactReport[] = [];
  for (const source of manifest.sources) {
    const adapted = unvendoredAdaptedSkills(manifest, source);
    const evidence = [
      ...new Set([
        ...adapted.map((skill) => skill.evidenceSha),
        ...source.artifacts.flatMap((artifact) => artifact.status === "active" ? [artifact.baseSha] : []),
      ]),
    ];
    if (evidence.length === 0 && adapted.length === 0) {
      artifacts.push(...source.artifacts.map((artifact) => checkOnlineArtifact(root, manifest, source, artifact)));
      continue;
    }
    const remote = prepareRemote(source, evidence);
    try {
      if (adapted.length > 0) reviews.push(...reviewAdapted(source, adapted, remote));
      artifacts.push(...source.artifacts.map((artifact) =>
        checkOnlineArtifact(root, manifest, source, artifact, remote)));
    } finally {
      remote.cleanup();
    }
  }
  return {
    schema_version: 1,
    mode: "check",
    artifacts,
    reviews,
  };
}

interface CandidateResult {
  report: ArtifactReport;
  selected?: readonly TreeEntry[];
  patched?: readonly TreeEntry[];
  candidateDate?: string;
}

export function commitTimestamp(gitDirectory: string, revision: FullSha): string {
  const raw = runText("git", ["--git-dir", gitDirectory, "show", "-s", "--format=%cI", revision]);
  const parsed = new Date(raw);
  if (Number.isNaN(parsed.valueOf())) throw new SyncError(`invalid commit timestamp '${raw}'`);
  return parsed.toISOString().replace(".000Z", "Z");
}

type CandidateGate =
  | { ok: true; patched: readonly TreeEntry[] }
  | { ok: false; failure: string };

/**
 * Decides whether a changed candidate can be applied: no upstream deletions
 * without approval, the local patches replay cleanly, and the patched tree is
 * within policy. Check and update modes share it so their conclusions agree.
 */
function gateCandidate(
  root: string,
  manifest: UpstreamManifest,
  artifact: UpstreamArtifact,
  base: readonly TreeEntry[],
  candidate: readonly TreeEntry[],
): CandidateGate {
  const newPaths = new Set(candidate.map((entry) => entry.path));
  const deletions = base.map((entry) => entry.path).filter((pathname) => !newPaths.has(pathname));
  if (deletions.length > 0) return { ok: false, failure: `unapproved-deletions:${deletions.sort().join(",")}` };
  try {
    const patched = replayPatches(root, artifact, candidate);
    validateEntries(patched, effectivePolicy(manifest, artifact), `${artifact.id} candidate`);
    return { ok: true, patched };
  } catch {
    return { ok: false, failure: "candidate-patch-conflict" };
  }
}

function candidateResult(
  root: string,
  manifest: UpstreamManifest,
  source: UpstreamSource,
  artifact: UpstreamArtifact,
): CandidateResult {
  const offline = verifyLocalLock(root, manifest, source, artifact);
  if (artifact.status !== "active") return { report: offline };
  const remote = prepareRemote(source, [artifact.baseSha]);
  try {
    const base = readGitSelection(remote.gitDirectory, artifact.baseSha, artifact, manifest);
    if (digestTree(base) !== artifact.baseTreeDigest) {
      throw new SyncError(`${artifact.id}: base tree digest does not match manifest`);
    }
    const reconstructed = lockEntries(replayPatches(root, artifact, base), artifact);
    const local = lockEntries(walkLocal(safeAbsolute(root, artifact.localPath)), artifact);
    const reconstructionMismatch = changedPaths(reconstructed, local);
    if (reconstructionMismatch.length > 0) {
      throw new SyncError(
        `${artifact.id}: reconstructed base differs from local tree: ${reconstructionMismatch.join(", ")}`,
      );
    }
    let candidate: readonly TreeEntry[];
    try {
      candidate = readGitSelection(remote.gitDirectory, remote.candidate, artifact, manifest);
    } catch (error) {
      return {
        report: {
          ...offline,
          candidate_sha: remote.candidate,
          conclusion: "validation-failed",
          patch: { ...offline.patch, base: "applied" },
          verification: [...offline.verification, `candidate-validation:${(error as Error).message}`],
        },
      };
    }
    const differences = changedPaths(base, candidate);
    const actualLicense = licenseExpression(source, remote.gitDirectory, remote.candidate, candidate);
    if (actualLicense !== source.license.expression) {
      return {
        report: {
          ...offline,
          candidate_sha: remote.candidate,
          conclusion: "license-changed",
          changed_paths: differences,
          license: {
            expected: source.license.expression,
            actual: actualLicense,
            status: actualLicense === null ? "missing" : "changed",
          },
          patch: { ...offline.patch, base: "applied" },
        },
      };
    }
    if (differences.length === 0) {
      return {
        report: {
          ...offline,
          candidate_sha: remote.candidate,
          conclusion: "no-changes",
          license: { expected: source.license.expression, actual: actualLicense, status: "unchanged" },
          patch: { ...offline.patch, base: "applied", candidate: "applied" },
        },
      };
    }

    const gate = gateCandidate(root, manifest, artifact, base, candidate);
    if (!gate.ok) {
      return {
        report: {
          ...offline,
          candidate_sha: remote.candidate,
          conclusion: "conflict",
          changed_paths: differences,
          license: { expected: source.license.expression, actual: actualLicense, status: "unchanged" },
          patch: { ...offline.patch, base: "applied", candidate: "conflict" },
          verification: [...offline.verification, gate.failure],
        },
      };
    }
    return {
      report: {
        ...offline,
        candidate_sha: remote.candidate,
        conclusion: "update-available",
        changed_paths: differences,
        license: { expected: source.license.expression, actual: actualLicense, status: "unchanged" },
        patch: { ...offline.patch, base: "applied", candidate: "applied" },
        verification: [...offline.verification, "base-tree-digest", "candidate-selection", "license", "candidate-patch"],
      },
      selected: candidate,
      patched: gate.patched,
      candidateDate: commitTimestamp(remote.gitDirectory, remote.candidate),
    };
  } finally {
    remote.cleanup();
  }
}

type TrackedFile =
  | { kind: "file"; bytes: Buffer; mode: number }
  | { kind: "symlink"; target: string };

interface TrackedSnapshot {
  files: ReadonlyMap<string, TrackedFile>;
}

function requireCleanWorktree(root: string): void {
  const status = runText("git", ["status", "--porcelain", "--untracked-files=all"], root);
  if (status) throw new SyncError("update mode requires a clean worktree");
}

function snapshotTrackedFiles(root: string): TrackedSnapshot {
  const files = new Map<string, TrackedFile>();
  for (const repositoryPath of run("git", ["ls-files", "-z"], root).toString("utf8").split("\0").filter(Boolean)) {
    const absolute = safeAbsolute(root, repositoryPath);
    const stat = fs.lstatSync(absolute);
    if (stat.isSymbolicLink()) {
      // Snapshot the link itself, including dangling links, without reading its target.
      files.set(repositoryPath, { kind: "symlink", target: fs.readlinkSync(absolute) });
    } else if (stat.isFile()) {
      files.set(repositoryPath, { kind: "file", bytes: fs.readFileSync(absolute), mode: stat.mode & 0o777 });
    } else {
      throw new SyncError(`tracked path '${repositoryPath}' is not a regular file or symlink`);
    }
  }
  return { files };
}

function restoreSnapshot(root: string, snapshot: TrackedSnapshot): void {
  const status = run("git", ["status", "--porcelain", "-z", "--untracked-files=all"], root)
    .toString("utf8").split("\0").filter(Boolean);
  for (const entry of status) {
    if (!entry.startsWith("?? ")) continue;
    const repositoryPath = entry.slice(3);
    const absolute = safeAbsolute(root, repositoryPath);
    fs.rmSync(absolute, { recursive: true, force: true });
  }
  for (const [repositoryPath, file] of snapshot.files) {
    const absolute = safeAbsolute(root, repositoryPath);
    fs.mkdirSync(path.dirname(absolute), { recursive: true });
    // Remove a replacement link before writing so rollback cannot follow it.
    fs.rmSync(absolute, { recursive: true, force: true });
    if (file.kind === "symlink") {
      fs.symlinkSync(file.target, absolute);
    } else {
      fs.writeFileSync(absolute, file.bytes, { mode: file.mode });
      fs.chmodSync(absolute, file.mode);
    }
  }
}

function updateManifestLock(
  root: string,
  sourceId: string,
  artifactId: string,
  candidateSha: FullSha,
  candidateDate: string,
  baseDigest: Sha256Digest,
  localDigest: Sha256Digest,
): void {
  const manifestPath = path.join(root, "upstream.yaml");
  const text = fs.readFileSync(manifestPath, "utf8");
  const document = YAML.parseDocument(text);
  if (document.errors.length > 0) throw new SyncError(`upstream.yaml: ${document.errors[0].message}`);
  const raw = document.toJS() as Record<string, unknown>;
  const sources = raw.sources as Record<string, unknown>[];
  const sourceIndex = sources.findIndex((source) => source.id === sourceId);
  if (sourceIndex === -1) throw new SyncError(`manifest source '${sourceId}' disappeared`);
  const artifacts = sources[sourceIndex].artifacts as Record<string, unknown>[];
  const artifactIndex = artifacts.findIndex((artifact) => artifact.id === artifactId);
  if (artifactIndex === -1) throw new SyncError(`manifest artifact '${artifactId}' disappeared`);
  const base = ["sources", sourceIndex, "artifacts", artifactIndex] as const;
  fs.writeFileSync(manifestPath, rewriteLockFields(text, base, {
    base_sha: candidateSha,
    base_tree_digest: baseDigest,
    local_tree_digest: localDigest,
    checked_sha: candidateSha,
    checked_at: candidateDate,
    candidate_sha: null,
    imported_at: candidateDate,
  }));
}

function readsBackAs(value: string): boolean {
  try {
    return YAML.parse(value) === value;
  } catch {
    return false;
  }
}

/**
 * Replaces the given scalar values under `base` in place, by source range.
 *
 * Re-serializing the whole document restyles every other node (multi-line flow
 * maps collapse onto one line), so a one-artifact update would churn unrelated
 * manifest entries. Each key must already exist as a scalar. The result is
 * re-parsed and checked before it is returned.
 */
export function rewriteLockFields(
  text: string,
  base: readonly (string | number)[],
  fields: Readonly<Record<string, string | null>>,
): string {
  const document = YAML.parseDocument(text);
  if (document.errors.length > 0) throw new SyncError(`upstream.yaml: ${document.errors[0].message}`);
  const edits: { start: number; end: number; replacement: string }[] = [];
  for (const [key, value] of Object.entries(fields)) {
    const node = document.getIn([...base, key], true);
    if (!YAML.isScalar(node) || !node.range) {
      throw new SyncError(`upstream.yaml: lock field '${key}' is missing or not a scalar`);
    }
    const quoted = node.type === YAML.Scalar.QUOTE_DOUBLE || node.type === YAML.Scalar.QUOTE_SINGLE;
    // Keep the node's quoting; quote a plain value YAML would not read back as this string.
    const replacement = value === null
      ? "null"
      : !quoted && !/\s/.test(value) && readsBackAs(value) ? value : JSON.stringify(value);
    edits.push({ start: node.range[0], end: node.range[1], replacement });
  }
  let output = text;
  for (const edit of edits.sort((a, b) => b.start - a.start)) {
    output = output.slice(0, edit.start) + edit.replacement + output.slice(edit.end);
  }
  const check = YAML.parseDocument(output);
  for (const [key, value] of Object.entries(fields)) {
    if (check.errors.length > 0 || check.getIn([...base, key]) !== value) {
      throw new SyncError(`upstream.yaml: lock field '${key}' did not round-trip`);
    }
  }
  return output;
}

function defaultVerification(root: string): readonly string[] {
  run("bun", ["run", "build"], root);
  run("bun", ["test", "./tests"], root);
  run("bun", ["run", "validate"], root);
  return ["bun run build", "bun test ./tests", "bun run validate"];
}

function carryUnownedFiles(
  source: string,
  stage: string,
  owned: readonly TreeEntry[],
): void {
  const ownedPaths = new Set(owned.map((entry) => entry.path));
  const visit = (directory: string, prefix = ""): void => {
    for (const item of fs.readdirSync(directory, { withFileTypes: true })) {
      if (skipLocalEntry(item.name, prefix)) continue;
      const relative = prefix ? `${prefix}/${item.name}` : item.name;
      const absolute = path.join(directory, item.name);
      if (item.isDirectory()) {
        visit(absolute, relative);
        continue;
      }
      if (!item.isFile() || ownedPaths.has(relative)) continue;
      const target = safeAbsolute(stage, relative);
      fs.mkdirSync(path.dirname(target), { recursive: true });
      fs.copyFileSync(absolute, target);
    }
  };
  visit(source);
}

function installCandidate(
  root: string,
  manifest: UpstreamManifest,
  source: UpstreamSource,
  artifact: UpstreamArtifact & { status: "active" },
  result: CandidateResult & { selected: readonly TreeEntry[]; patched: readonly TreeEntry[]; candidateDate: string },
  options: UpdateOptions,
): ArtifactReport {
  const candidateSha = result.report.candidate_sha;
  if (!candidateSha) throw new SyncError(`${artifact.id}: candidate SHA is missing`);
  const snapshot = snapshotTrackedFiles(root);
  const localDirectory = safeAbsolute(root, artifact.localPath);
  // Generators and validators discover every directory under skills/. Keep
  // temporary copies in Git's private directory, including in linked worktrees.
  const gitDirectory = runText("git", ["rev-parse", "--absolute-git-dir"], root);
  const temporary = fs.mkdtempSync(path.join(gitDirectory, "trove-sync-"));
  const stage = path.join(temporary, "stage");
  const backup = path.join(temporary, "backup");
  try {
    fs.mkdirSync(stage, { recursive: true });
    writeEntries(stage, lockEntries(result.patched, artifact));
    // The swap replaces the whole directory, but walkLocal deliberately
    // ignores generated SKILL.md files, so they are absent from
    // result.patched. Carry them across so the rename never destroys a file
    // the sync does not own. `local_only` paths are omitted from the lock
    // the same way: write the owned tree, then copy Trove-authored files
    // from the previous directory. `bun run build` rewrites generated
    // SKILL.md afterwards; this keeps the swap non-destructive even when
    // verification is customized.
    carryUnownedFiles(localDirectory, stage, lockEntries(result.patched, artifact));
    fs.renameSync(localDirectory, backup);
    fs.renameSync(stage, localDirectory);
    updateManifestLock(
      root,
      source.id,
      artifact.id,
      candidateSha,
      result.candidateDate,
      digestTree(result.selected),
      digestTree(lockEntries(result.patched, artifact)),
    );
    const verification = (options.verify ?? defaultVerification)(root);
    return {
      ...result.report,
      conclusion: "updated",
      verification: [...result.report.verification, ...verification],
    };
  } catch (error) {
    restoreSnapshot(root, snapshot);
    return {
      ...result.report,
      conclusion: "validation-failed",
      verification: [...result.report.verification, `validation-failed:${(error as Error).message}`],
    };
  } finally {
    fs.rmSync(temporary, { recursive: true, force: true });
  }
}

export function updateArtifacts(
  root: string,
  manifest: UpstreamManifest,
  selection: { artifactId?: string; sourceId?: string },
  options: UpdateOptions = {},
): SyncReport {
  requireCleanWorktree(root);
  const targets = manifest.sources.flatMap((source) =>
    source.artifacts
      .filter((artifact) => selection.artifactId ? artifact.id === selection.artifactId : source.id === selection.sourceId)
      .map((artifact) => ({ source, artifact })),
  );
  if (targets.length === 0) {
    throw new SyncError(selection.artifactId
      ? `unknown artifact '${selection.artifactId}'`
      : `unknown or empty source '${selection.sourceId ?? ""}'`);
  }

  const reports: ArtifactReport[] = [];
  for (const { source, artifact } of targets) {
    const currentManifest = manifest;
    const result = candidateResult(root, currentManifest, source, artifact);
    if (
      artifact.status === "active" &&
      result.report.conclusion === "update-available" &&
      result.selected && result.patched && result.candidateDate
    ) {
      reports.push(installCandidate(
        root,
        currentManifest,
        source,
        artifact,
        result as CandidateResult & { selected: readonly TreeEntry[]; patched: readonly TreeEntry[]; candidateDate: string },
        options,
      ));
    } else {
      reports.push(result.report);
    }
    if (!["no-changes", "updated"].includes(reports.at(-1)?.conclusion ?? "")) break;
  }
  return { schema_version: 1, mode: "update", artifacts: reports };
}

export function stableJson(report: SyncReport): string {
  return `${JSON.stringify(report, null, 2)}\n`;
}

export function renderMarkdown(report: SyncReport): string {
  const lines = [
    "# Upstream sync report",
    "",
    `Mode: ${report.mode}`,
    "",
    "| Artifact | Base | Candidate | Conclusion | Changed paths |",
    "|---|---|---|---|---|",
  ];
  for (const artifact of report.artifacts) {
    lines.push(
      `| ${artifact.artifact} | ${artifact.old_sha ?? "unproven"} | ${artifact.candidate_sha ?? "not checked"} | ${artifact.conclusion} | ${artifact.changed_paths.join("<br>") || "none"} |`,
    );
  }
  for (const artifact of report.artifacts) {
    lines.push(
      "",
      `## ${artifact.artifact}`,
      "",
      `License: ${artifact.license.status} (${artifact.license.actual ?? "missing"}; expected ${artifact.license.expected})`,
      "",
      `Patch: digest ${artifact.patch.digest}, base ${artifact.patch.base}, candidate ${artifact.patch.candidate}`,
      "",
      "Verification:",
      "",
      ...artifact.verification.map((check) => `- ${check}`),
    );
  }
  if (report.reviews && report.reviews.length > 0) {
    lines.push("", "## Adapted reviews", "");
    lines.push("| Skill | Source | Conclusion | Range | Changed paths |");
    lines.push("|---|---|---|---|---|");
    for (const review of report.reviews) {
      lines.push(
        `| ${review.skill} | ${review.source} | review due | ${review.range} | ${review.changed_paths.join("<br>") || "none"} |`,
      );
    }
  }
  // The workflow posts this markdown as the update PR body, so a report that
  // actually moved bytes carries the review checklist the sync plan §3.4
  // requires. A check-mode summary stays uncluttered.
  if (report.artifacts.some((artifact) => artifact.conclusion === "updated")) {
    lines.push("", "## Review checklist", "");
    lines.push(
      "1. Are there new or removed scripts? Does the front still describe the skill truthfully?",
      "2. Did either transform's match count change?",
      "3. Does the diff add any import outside the standard library, any network use, or any `subprocess` call with `shell=True`?",
      "4. Any new file over the policy limits?",
      "5. Do the Trove tests in `tests/` pass?",
    );
  }
  return `${lines.join("\n")}\n`;
}
