import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';

import {
  buildLatestManifest,
  extractChangelogSection,
  validateLatestManifest,
} from '../scripts/generate-latest-json.mjs';

const VALID_MINISIGN_SIG = Buffer.from(
  'untrusted comment: signature from tauri secret key\nRWQAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=\n',
  'utf8',
).toString('base64');

function createFixtureDir(opts = {}) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'prism-release-test-'));
  fs.writeFileSync(path.join(dir, 'PrismSpace-Setup.exe'), 'fake-exe-bytes');
  fs.writeFileSync(path.join(dir, 'PrismSpace-Setup.exe.sig'), opts.winSig ?? VALID_MINISIGN_SIG);
  fs.writeFileSync(
    path.join(dir, 'PrismSpace-Setup.exe.sha256'),
    opts.winSha ?? `${'a'.repeat(64)}  PrismSpace-Setup.exe\n`,
  );
  fs.writeFileSync(path.join(dir, 'prismspace.deb'), 'fake-deb-bytes');
  fs.writeFileSync(path.join(dir, 'prismspace.deb.sig'), opts.debSig ?? VALID_MINISIGN_SIG);
  if (!opts.skipRpm) {
    fs.writeFileSync(path.join(dir, 'prismspace.rpm'), 'fake-rpm-bytes');
    fs.writeFileSync(path.join(dir, 'prismspace.rpm.sig'), opts.rpmSig ?? VALID_MINISIGN_SIG);
  }
  return dir;
}

test('buildLatestManifest outputs separate deb/rpm/windows targets with actual signatures', () => {
  const dir = createFixtureDir();
  try {
    const manifest = buildLatestManifest({
      version: '1.2.0',
      notes: '- Performance improvements\n- Signed updater support',
      pubDate: '2026-12-25T18:00:00Z',
      repo: 'Prismaibrowser/prismspace-pc',
      tag: 'v1.2.0',
      assetsDir: dir,
    });

    assert.equal(manifest.version, '1.2.0');
    assert.equal(manifest.pub_date, '2026-12-25T18:00:00.000Z');
    assert.equal(
      manifest.platforms['windows-x86_64'].url,
      'https://github.com/Prismaibrowser/prismspace-pc/releases/download/v1.2.0/PrismSpace-Setup.exe',
    );
    assert.equal(
      manifest.platforms['windows-x86_64-nsis'].url,
      'https://github.com/Prismaibrowser/prismspace-pc/releases/download/v1.2.0/PrismSpace-Setup.exe',
    );
    assert.equal(
      manifest.platforms['linux-x86_64-deb'].url,
      'https://github.com/Prismaibrowser/prismspace-pc/releases/download/v1.2.0/prismspace.deb',
    );
    assert.equal(
      manifest.platforms['linux-x86_64-rpm'].url,
      'https://github.com/Prismaibrowser/prismspace-pc/releases/download/v1.2.0/prismspace.rpm',
    );
    assert.equal(manifest.platforms['linux-x86_64-deb'].signature, VALID_MINISIGN_SIG);
    assert.equal(manifest.platforms['linux-x86_64-rpm'].signature, VALID_MINISIGN_SIG);
    assert.doesNotThrow(() => validateLatestManifest(manifest));
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

test('buildLatestManifest rejects URL in signature field and missing RPM artifact', () => {
  const dirUrlSig = createFixtureDir({
    debSig: 'https://github.com/Prismaibrowser/prismspace-pc/releases/download/v1.2.0/prismspace.deb.sig',
  });
  try {
    assert.throws(
      () =>
        buildLatestManifest({
          version: '1.2.0',
          repo: 'Prismaibrowser/prismspace-pc',
          assetsDir: dirUrlSig,
        }),
      /not a URL/i,
    );
  } finally {
    fs.rmSync(dirUrlSig, { recursive: true, force: true });
  }

  const dirMissingRpm = createFixtureDir({ skipRpm: true });
  try {
    assert.throws(
      () =>
        buildLatestManifest({
          version: '1.2.0',
          repo: 'Prismaibrowser/prismspace-pc',
          assetsDir: dirMissingRpm,
        }),
      /Missing required binary artifact/i,
    );
  } finally {
    fs.rmSync(dirMissingRpm, { recursive: true, force: true });
  }
});

test('extractChangelogSection extracts matching version section and stops at next heading', () => {
  const sample = `# Changelog

## [0.2.0] - 2027-01-10
### Added
- Next release note

## [0.1.0] - 2026-12-25
### Highlights
- First release note
- Second release note
`;
  assert.equal(
    extractChangelogSection(sample, 'v0.1.0'),
    '### Highlights\n- First release note\n- Second release note',
  );
  assert.equal(extractChangelogSection(sample, '0.2.0'), '### Added\n- Next release note');
  assert.equal(extractChangelogSection(sample, '9.9.9'), '');
});
