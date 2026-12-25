import { spawnSync } from 'node:child_process';
import { chmod, cp, mkdtemp, mkdir, readdir, rm, symlink } from 'node:fs/promises';
import { createRequire } from 'node:module';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const projectRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const desktopBuildRoot = path.join(projectRoot, '.desktop-build');
await mkdir(desktopBuildRoot, { recursive: true });
// Keep temporary export staging on the same filesystem/drive as projectRoot so
// Windows Next.js/webpack never computes cross-drive relative paths (C: vs D:).
const tempRoot = await mkdtemp(path.join(desktopBuildRoot, 'static-export-'));
const buildRoot = path.join(tempRoot, 'app');
const require = createRequire(import.meta.url);
const nextBinary = require.resolve('next/dist/bin/next', { paths: [projectRoot] });

const passthroughEnv = ['PATH', 'HOME', 'USERPROFILE', 'SystemRoot', 'TMP', 'TEMP'];
const buildEnv = Object.fromEntries(
  passthroughEnv.filter((key) => process.env[key]).map((key) => [key, process.env[key]]),
);
Object.assign(buildEnv, {
  NODE_ENV: 'production',
  NEXT_TELEMETRY_DISABLED: '1',
  PRISM_DESKTOP_BUILD: '1',
});
for (const key of ['NEXT_PUBLIC_SITE_URL', 'NEXT_PUBLIC_POSTHOG_HOST', 'NEXT_PUBLIC_POSTHOG_PROJECT_TOKEN']) {
  if (process.env[key]) buildEnv[key] = process.env[key];
}
const linkType = process.platform === 'win32' ? 'junction' : 'dir';

async function makeDirectoriesWritable(directory) {
  await chmod(directory, 0o700);
  for (const entry of await readdir(directory, { withFileTypes: true })) {
    if (entry.isDirectory()) {
      await makeDirectoriesWritable(path.join(directory, entry.name));
    }
  }
}

try {
  await mkdir(buildRoot, { recursive: true });
  await cp(path.join(projectRoot, 'app'), path.join(buildRoot, 'app'), { recursive: true });
  await makeDirectoriesWritable(path.join(buildRoot, 'app'));
  await rm(path.join(buildRoot, 'app', 'api'), { recursive: true, force: true });
  await rm(path.join(buildRoot, 'app', 'health', 'route.ts'), { force: true });
  for (const name of ['components', 'hooks', 'lib', 'public']) {
    await symlink(path.join(projectRoot, name), path.join(buildRoot, name), linkType);
  }
  for (const name of ['quotes.json', 'next.config.js', 'package.json', 'postcss.config.mjs', 'tailwind.config.ts', 'tsconfig.json']) {
    await cp(path.join(projectRoot, name), path.join(buildRoot, name));
  }
  await symlink(path.join(projectRoot, 'node_modules'), path.join(buildRoot, 'node_modules'), linkType);

  const build = spawnSync(process.execPath, [nextBinary, 'build', '--webpack'], {
    cwd: buildRoot,
    env: buildEnv,
    stdio: 'inherit',
  });
  if (build.error) throw build.error;
  if (build.status !== 0) throw new Error(`Next.js static export failed with status ${build.status}`);

  await rm(path.join(projectRoot, 'out'), { recursive: true, force: true });
  await cp(path.join(buildRoot, 'out'), path.join(projectRoot, 'out'), { recursive: true });
} finally {
  await rm(tempRoot, { recursive: true, force: true });
}
