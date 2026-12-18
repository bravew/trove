// Maintainer-only checks. Never fetch or run a floating installer in PR CI.
export const pins = {
  agy: {
    version: "1.5.32",
    github: "https://api.github.com/repos/google-antigravity/antigravity-cli/releases/latest",
    feed: "https://antigravity-cli-auto-updater-974169037036.us-central1.run.app/manifests/darwin_arm64.json",
    asset: "agy_cli_mac_arm64.tar.gz",
    archiveSha256: "635d63a0ef40890a9f5ed2079278925e3de568ae543e777309ead23b33699c82",
    binarySha256: "1eb7aa7b5e2129b4a4996fef0f45466c6e371a3745833c6e1a222c8116b4c2c5",
  },
  gemini: {
    version: "0.74.0",
    github: "https://api.github.com/repos/google-gemini/gemini-cli/releases/latest",
    feed: "https://registry.npmjs.org/@google%2fgemini-cli/latest",
    asset: "gemini-cli-bundle.zip",
    archiveSha256: "b4c6e1f7eec331d17c8b1dc96506953c35c7dc1af3e1b2ecb4d47f62ae2ba552",
    bundleSha256: "7ef04a045e13a3c2ffb9f0436f585fa9e052eadcfbdc40913ad4c922d75ea089",
  },
};

async function readFeed(url: string): Promise<unknown> {
  const response = await fetch(url, { signal: AbortSignal.timeout(20_000) });
  if (!response.ok) throw new Error(`${new URL(url).hostname}: HTTP ${response.status}`);
  return response.json();
}

export async function checkReleases(read = readFeed) {
  const drift: string[] = [];
  for (const [client, pin] of Object.entries(pins)) {
    const [gh, feed] = await Promise.all([read(pin.github), read(pin.feed)]);
    if (!gh || typeof gh !== "object" || !("tag_name" in gh) || typeof gh.tag_name !== "string" ||
        !feed || typeof feed !== "object" || !("version" in feed) || typeof feed.version !== "string") {
      throw new Error(`Malformed ${client} stable release data`);
    }
    const tag = gh.tag_name.replace(/^v/, "");
    if (tag !== pin.version || feed.version !== pin.version) {
      drift.push(`${client}: pinned ${pin.version}, GitHub ${tag}, distribution ${feed.version}`);
    } else if (!("assets" in gh) || !Array.isArray(gh.assets) ||
        !gh.assets.some(asset => asset?.name === pin.asset && asset.digest === `sha256:${pin.archiveSha256}`)) {
      drift.push(`${client}: missing or changed ${pin.asset} at ${pin.version}`);
    }
  }
  return drift;
}

if (import.meta.main) {
  const drift = await checkReleases();
  if (drift.length) {
    console.error("Stable release drift. Review checksums and rerun native tests before updating pins and host matrix.");
    console.error(drift.join("\n"));
    process.exitCode = 1;
  } else {
    console.log(`Stable releases match: agy ${pins.agy.version}, Gemini CLI ${pins.gemini.version}. No native tests run.`);
  }
}
