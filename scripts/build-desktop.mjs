import fs from 'node:fs';
import path from 'node:path';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const envFile = path.join(root, 'backend', '.env');
const cli = path.join(root, 'node_modules', '@tauri-apps', 'cli', 'tauri.js');

function readEnvFile(filePath) {
  if (!fs.existsSync(filePath)) return {};
  const values = {};
  for (const line of fs.readFileSync(filePath, 'utf8').split(/\r?\n/)) {
    const match = line.match(/^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$/);
    if (!match) continue;
    let value = match[2];
    if ((value.startsWith('"') && value.endsWith('"')) || (value.startsWith("'") && value.endsWith("'"))) {
      value = value.slice(1, -1);
    } else {
      value = value.replace(/\s+#.*$/, '');
    }
    values[match[1]] = value.trim();
  }
  return values;
}

const fileValues = readEnvFile(envFile);
const inherited = process.env;
const googleClientId = inherited.PRISM_GOOGLE_DESKTOP_CLIENT_ID
  || inherited.GOOGLE_CLIENT_ID
  || fileValues.PRISM_GOOGLE_DESKTOP_CLIENT_ID
  || fileValues.GOOGLE_CLIENT_ID;
const githubClientId = inherited.PRISM_GITHUB_OAUTH_CLIENT_ID
  || inherited.GITHUB_CLIENT_ID
  || fileValues.PRISM_GITHUB_OAUTH_CLIENT_ID
  || fileValues.GITHUB_CLIENT_ID;

if (!googleClientId || !githubClientId) {
  process.stderr.write('Desktop OAuth client IDs are missing. Set GOOGLE_CLIENT_ID and PRISM_GITHUB_OAUTH_CLIENT_ID in backend/.env or provide PRISM_GOOGLE_DESKTOP_CLIENT_ID and PRISM_GITHUB_OAUTH_CLIENT_ID.\n');
  process.exit(1);
}

if (!fs.existsSync(cli)) {
  process.stderr.write('Tauri CLI is missing. Run npm ci before building the desktop app.\n');
  process.exit(1);
}

const args = process.argv.slice(2);
const tauriCommand = args[0] === '--dev' ? 'dev' : 'build';
if (args[0] === '--dev') args.shift();

const result = spawnSync(process.execPath, [cli, tauriCommand, ...args], {
  cwd: root,
  stdio: 'inherit',
  env: {
    ...inherited,
    PRISM_GOOGLE_DESKTOP_CLIENT_ID: googleClientId,
    PRISM_GITHUB_OAUTH_CLIENT_ID: githubClientId,
  },
});

if (result.error) throw result.error;
process.exit(result.status ?? 1);
