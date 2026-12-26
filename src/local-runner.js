import { spawn } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import { access, readFile } from 'node:fs/promises';
import { createServer } from 'node:net';
import { homedir } from 'node:os';
import path from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';

// Use the installed Ollama runtime and weights. No downloads, settings changes
// or public listener. The child lives for a single analysis.
async function freePort() {
  const server = createServer();
  await new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(0, '127.0.0.1', resolve);
  });
  const { port } = server.address();
  await new Promise(resolve => server.close(resolve));
  return port;
}

export async function startLocalRunner(slots = 1) {
  if (![1, 2, 3].includes(slots)) throw new RangeError('Invalid vision slot count');
  const lib = path.join(process.env.LOCALAPPDATA, 'Programs', 'Ollama', 'lib', 'ollama');
  const cuda = path.join(lib, 'cuda_v12');
  const exe = path.join(lib, 'llama-server.exe');
  const backend = path.join(cuda, 'ggml-cuda.dll');
  const root = process.env.OLLAMA_MODELS || path.join(homedir(), '.ollama', 'models');
  const manifest = JSON.parse(await readFile(path.join(root, 'manifests', 'registry.ollama.ai',
    'library', 'qwen3-vl', '2b-instruct'), 'utf8'));
  function blob(type) {
    const id = manifest.layers.find(l => l.mediaType === 'application/vnd.ollama.image.' + type)?.digest;
    if (!/^sha256:[a-f0-9]{64}$/.test(id)) throw new Error('Missing local vision weights');
    return path.join(root, 'blobs', id.replace(':', '-'));
  }
  const model = blob('model');
  const projector = blob('projector');
  await Promise.all([exe, backend, model, projector].map(file => access(file)));
  const port = await freePort();
  const url = 'http://127.0.0.1:' + port;
  const key = randomBytes(32).toString('hex');
  const headers = { Authorization: 'Bearer ' + key, 'Content-Type': 'application/json' };
  const env = { ...process.env, GGML_BACKEND_PATH: backend, LLAMA_API_KEY: key };
  const pathKey = Object.keys(env).find(k => k.toUpperCase() === 'PATH') || 'Path';
  env[pathKey] = cuda + ';' + env[pathKey];
  const child = spawn(exe, ['--model', model, '--mmproj', projector, '--host', '127.0.0.1',
    '--port', String(port), '--no-webui', '--offline', '-c', String(2048 * slots),
    '-np', String(slots), ...(slots > 1 ? ['--cont-batching'] : []),
    '--no-jinja', '--chat-template', 'chatml', '--image-min-tokens', '144',
    '--image-max-tokens', '1024', '-ngl', '99', '-b', '512', '-ub', '512'],
  { env, windowsHide: true, stdio: ['ignore', 'ignore', 'pipe'] });
  let log = '';
  let exited = false;
  child.stderr.on('data', b => { log = (log + b).slice(-4000); });
  child.on('error', e => { log = e.message; exited = true; });
  child.on('exit', () => { exited = true; });
  function close() {
    process.off('exit', close);
    if (!exited) child.kill();
  }
  process.once('exit', close);
  try {
    for (let i = 0; i < 150 && !exited; i++) {
      await delay(150);
      const ready = await fetch(url + '/health', { signal: AbortSignal.timeout(500), redirect: 'error' }).catch(() => null);
      if (!ready?.ok) continue;
      const check = await fetch(url + '/v1/models', { signal: AbortSignal.timeout(2000) });
      if (check.status !== 401) throw new Error('Local runner authentication unavailable');
      const authorized = await fetch(url + '/v1/models', { headers, redirect: 'error', signal: AbortSignal.timeout(2000) });
      if (!authorized.ok || exited) throw new Error('Local runner was not ready');
      return { close, async caption(image, prompt) {
        const response = await fetch(url + '/v1/chat/completions', {
          method: 'POST', headers, redirect: 'error', signal: AbortSignal.timeout(60000),
          body: JSON.stringify({ model: 'local', temperature: 0, max_tokens: 72,
            messages: [{ role: 'user', content: [
              { type: 'image_url', image_url: { url: 'data:image/jpeg;base64,' + image.toString('base64') } },
              { type: 'text', text: prompt },
            ] }] }),
        });
        if (!response.ok) throw new Error('Local runner HTTP ' + response.status);
        const result = await response.json();
        const choice = result.choices?.[0];
        if (choice?.finish_reason !== 'stop' || !choice.message?.content?.trim()) return null;
        return choice.message.content.trim();
      } };
    }
    throw new Error('Local runner failed to start: ' + log.slice(-400));
  } catch (err) {
    close();
    throw err;
  }
}
