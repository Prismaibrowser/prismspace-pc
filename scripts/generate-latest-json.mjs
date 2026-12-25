#!/usr/bin/env node
/**
 * Copyright 2026 Prism AI Labs.
 * SPDX-License-Identifier: Apache-2.0
 *
 * Generates and validates Tauri v2 `latest.json` from built Windows NSIS,
 * Linux DEB, and Linux RPM installers and their Minisign `.sig` files.
 */

import fs from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const SEMVER_RE = /^\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$/;

function readNonEmptyFile(filePath, label) {
  if (!fs.existsSync(filePath)) {
    throw new Error(`Missing required release artifact (${label}): ${filePath}`);
  }
  const stat = fs.statSync(filePath);
  if (stat.size <= 0) {
    throw new Error(`Release artifact (${label}) is empty: ${filePath}`);
  }
  return fs.readFileSync(filePath, 'utf8').trim();
}

function assertBinaryExists(filePath, label) {
  if (!fs.existsSync(filePath)) {
    throw new Error(`Missing required binary artifact (${label}): ${filePath}`);
  }
  if (fs.statSync(filePath).size <= 0) {
    throw new Error(`Binary artifact (${label}) is empty: ${filePath}`);
  }
}

function validateSignatureContent(sig, label) {
  if (!sig) {
    throw new Error(`Empty signature content for ${label}`);
  }
  if (/^https?:\/\//i.test(sig)) {
    throw new Error(`Signature for ${label} must contain signature text, not a URL`);
  }
  // Tauri minisign signatures are base64-encoded multi-line payloads
  const decoded = Buffer.from(sig, 'base64').toString('utf8');
  if (!decoded.includes('untrusted comment:')) {
    throw new Error(`Signature for ${label} is not a valid base64 Minisign payload`);
  }
}

export function extractChangelogSection(changelogText, version) {
  const cleanVersion = String(version || '').replace(/^v/i, '').trim();
  if (!cleanVersion || !changelogText) {
    return '';
  }
  const escaped = cleanVersion.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const headerRe = new RegExp(`^##\\s+\\[${escaped}\\][^\\n]*$`, 'm');
  const match = headerRe.exec(changelogText);
  if (!match) {
    return '';
  }
  const afterHeader = changelogText.slice(match.index + match[0].length);
  const nextSectionMatch = /\n##\s+\[/.exec(afterHeader);
  const body = nextSectionMatch ? afterHeader.slice(0, nextSectionMatch.index) : afterHeader;
  return body.trim();
}

export function buildLatestManifest({
  version,
  notes,
  pubDate,
  repo,
  tag,
  assetsDir,
}) {
  const cleanVersion = String(version || '').replace(/^v/, '').trim();
  if (!SEMVER_RE.test(cleanVersion)) {
    throw new Error(`Invalid semantic version: "${version}"`);
  }
  const cleanRepo = String(repo || '').trim();
  if (!/^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/.test(cleanRepo)) {
    throw new Error(`Invalid GitHub repository slug: "${repo}"`);
  }
  const cleanTag = String(tag || `v${cleanVersion}`).trim();
  const baseUrl = `https://github.com/${cleanRepo}/releases/download/${cleanTag}`;

  const artifacts = {
    winExe: path.join(assetsDir, 'PrismSpace-Setup.exe'),
    winSig: path.join(assetsDir, 'PrismSpace-Setup.exe.sig'),
    winSha: path.join(assetsDir, 'PrismSpace-Setup.exe.sha256'),
    debPkg: path.join(assetsDir, 'prismspace.deb'),
    debSig: path.join(assetsDir, 'prismspace.deb.sig'),
    rpmPkg: path.join(assetsDir, 'prismspace.rpm'),
    rpmSig: path.join(assetsDir, 'prismspace.rpm.sig'),
  };

  assertBinaryExists(artifacts.winExe, 'Windows NSIS installer');
  assertBinaryExists(artifacts.debPkg, 'Linux DEB package');
  assertBinaryExists(artifacts.rpmPkg, 'Linux RPM package');

  const winSig = readNonEmptyFile(artifacts.winSig, 'Windows NSIS signature');
  const winSha = readNonEmptyFile(artifacts.winSha, 'Windows NSIS SHA-256');
  const debSig = readNonEmptyFile(artifacts.debSig, 'Linux DEB signature');
  const rpmSig = readNonEmptyFile(artifacts.rpmSig, 'Linux RPM signature');

  if (!/^[a-f0-9]{64}\s+PrismSpace-Setup\.exe$/i.test(winSha)) {
    throw new Error(`Malformed SHA-256 file content: "${winSha}"`);
  }

  validateSignatureContent(winSig, 'PrismSpace-Setup.exe.sig');
  validateSignatureContent(debSig, 'prismspace.deb.sig');
  validateSignatureContent(rpmSig, 'prismspace.rpm.sig');

  const parsedDate = pubDate ? new Date(pubDate) : new Date();
  if (Number.isNaN(parsedDate.getTime())) {
    throw new Error(`Invalid pubDate: "${pubDate}"`);
  }

  const manifest = {
    version: cleanVersion,
    notes: String(notes || '').trim() || `PrismSpace v${cleanVersion}`,
    pub_date: parsedDate.toISOString(),
    platforms: {
      'windows-x86_64': {
        signature: winSig,
        url: `${baseUrl}/PrismSpace-Setup.exe`,
      },
      'windows-x86_64-nsis': {
        signature: winSig,
        url: `${baseUrl}/PrismSpace-Setup.exe`,
      },
      'linux-x86_64-deb': {
        signature: debSig,
        url: `${baseUrl}/prismspace.deb`,
      },
      'linux-x86_64-rpm': {
        signature: rpmSig,
        url: `${baseUrl}/prismspace.rpm`,
      },
    },
  };

  validateLatestManifest(manifest);
  return manifest;
}

export function validateLatestManifest(manifest) {
  if (!manifest || typeof manifest !== 'object') {
    throw new Error('Manifest must be a JSON object');
  }
  if (!SEMVER_RE.test(String(manifest.version || ''))) {
    throw new Error(`Manifest version is invalid: ${manifest.version}`);
  }
  if (!manifest.pub_date || Number.isNaN(Date.parse(manifest.pub_date))) {
    throw new Error('Manifest pub_date must be a valid ISO-8601 timestamp');
  }
  const requiredTargets = [
    'windows-x86_64',
    'windows-x86_64-nsis',
    'linux-x86_64-deb',
    'linux-x86_64-rpm',
  ];
  for (const target of requiredTargets) {
    const entry = manifest.platforms?.[target];
    if (!entry) {
      throw new Error(`Manifest missing required platform target: ${target}`);
    }
    if (typeof entry.url !== 'string' || !entry.url.startsWith('https://')) {
      throw new Error(`Manifest URL for ${target} must use HTTPS`);
    }
    validateSignatureContent(entry.signature, target);
  }
}

function parseCliArgs(argv) {
  const opts = {};
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg.startsWith('--')) {
      const key = arg.slice(2);
      const val = argv[i + 1];
      if (val && !val.startsWith('--')) {
        opts[key] = val;
        i += 1;
      } else {
        opts[key] = 'true';
      }
    }
  }
  return opts;
}

const isMain = process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href;
if (isMain) {
  const args = parseCliArgs(process.argv.slice(2));
  const root = process.cwd();
  const tauriConf = JSON.parse(
    fs.readFileSync(path.join(root, 'src-tauri', 'tauri.conf.json'), 'utf8'),
  );
  const version = args.version || tauriConf.version;
  const repo = args.repo || process.env.GITHUB_REPOSITORY || 'Prismaibrowser/prismspace-pc';
  const tag = args.tag || `v${version.replace(/^v/, '')}`;
  const assetsDir = path.resolve(args['assets-dir'] || 'release-assets');
  const outPath = path.resolve(args.out || path.join(assetsDir, 'latest.json'));
  const notesFile = args['notes-file'];
  const changelogFile = args.changelog;
  let notes =
    notesFile && fs.existsSync(notesFile)
      ? fs.readFileSync(notesFile, 'utf8').trim()
      : String(args.notes || '').trim();
  if (!notes && changelogFile && fs.existsSync(changelogFile)) {
    notes = extractChangelogSection(fs.readFileSync(changelogFile, 'utf8'), version);
  }

  const manifest = buildLatestManifest({
    version,
    notes,
    pubDate: args['pub-date'],
    repo,
    tag,
    assetsDir,
  });

  if (args['notes-out']) {
    const notesOutPath = path.resolve(args['notes-out']);
    fs.mkdirSync(path.dirname(notesOutPath), { recursive: true });
    fs.writeFileSync(notesOutPath, `${manifest.notes}\n`, 'utf8');
  }

  fs.mkdirSync(path.dirname(outPath), { recursive: true });
  fs.writeFileSync(outPath, `${JSON.stringify(manifest, null, 2)}\n`, 'utf8');
  console.log(`Generated and validated ${outPath} for v${manifest.version}`);
}
