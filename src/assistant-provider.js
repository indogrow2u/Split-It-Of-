import { spawn } from 'node:child_process';
import { readFileSync } from 'node:fs';
import net from 'node:net';
import os from 'node:os';
import path from 'node:path';

function readClaudeBaseUrl() {
  if (process.env.ANTHROPIC_BASE_URL) return process.env.ANTHROPIC_BASE_URL;
  try {
    const settingsPath = path.join(os.homedir(), '.claude', 'settings.json');
    const settings = JSON.parse(readFileSync(settingsPath, 'utf8'));
    return String(settings?.env?.ANTHROPIC_BASE_URL || '').trim();
  } catch {
    return '';
  }
}

function checkLocalEndpointReachable(rawUrl, timeoutMs = 1500) {
  let parsed;
  try {
    parsed = new URL(rawUrl);
  } catch {
    return Promise.resolve({ ok: true });
  }
  const host = parsed.hostname;
  if (host !== 'localhost' && host !== '127.0.0.1' && host !== '::1') {
    return Promise.resolve({ ok: true });
  }
  const port = Number(parsed.port) || (parsed.protocol === 'https:' ? 443 : 80);
  return new Promise((resolve) => {
    const socket = net.createConnection({ host: host === 'localhost' ? '127.0.0.1' : host, port });
    let done = false;
    const finish = (result) => {
      if (done) return;
      done = true;
      socket.destroy();
      resolve(result);
    };
    socket.setTimeout(timeoutMs);
    socket.once('connect', () => finish({ ok: true }));
    socket.once('timeout', () => finish({ ok: false, url: rawUrl }));
    socket.once('error', () => finish({ ok: false, url: rawUrl }));
  });
}

function formatAssistantFailure(providerName, rawOutput) {
  const cleaned = String(rawOutput || '').trim().slice(-4000);
  if (providerName === 'Claude Code') {
    const baseUrl = readClaudeBaseUrl();
    if (/ECONNREFUSED|Connection refused/i.test(cleaned)) {
      const target = baseUrl || 'its configured API endpoint';
      return `${cleaned}\nClaude Code could not connect to ${target}. Start the local gateway (e.g. OmniRoute) or remove ANTHROPIC_BASE_URL from ~/.claude/settings.json, then click Retry Summary.`;
    }
    if (/unrecognized_model/i.test(cleaned) && /timed out|did not return a response/i.test(cleaned)) {
      return `${cleaned}\nClaude Code timed out using its configured model/gateway${baseUrl ? ` (${baseUrl})` : ''}. Check that the gateway is running and accepts the model in ~/.claude/settings.json.`;
    }
  }
  return cleaned;
}

export async function runAssistant(providerName, instruction, context, commandPath = '') {
  const prompt = `${instruction}\n\n${context}`;
  const providerCommandKey = `SIO_${providerName.toUpperCase().replace(/[^A-Z0-9]+/g, '_')}_COMMAND`;
  let executable = String(commandPath || process.env[providerCommandKey] || process.env.SIO_ASSISTANT_COMMAND || '').trim();
  let args;
  if (providerName === 'Claude Code') {
    const baseUrl = readClaudeBaseUrl();
    if (baseUrl) {
      const check = await checkLocalEndpointReachable(baseUrl);
      if (!check.ok) {
        throw new Error(`Claude Code could not connect to ${baseUrl}. Start the local gateway (e.g. OmniRoute) or remove ANTHROPIC_BASE_URL from ~/.claude/settings.json, then click Retry Summary.`);
      }
    }
    executable ||= 'claude';
    args = [
      '-p',
      '--model', 'sonnet',
      '--tools', '',
      '--disallowedTools', 'mcp__*',
      '--',
      'Use only the SIO notes supplied on standard input. Do not access files, videos, or other tools. Return the requested text only.',
    ];
  } else if (providerName === 'Codex') {
    executable ||= 'codex';
    args = [
      'exec', '--json', '--sandbox', 'read-only', '--ephemeral',
      '--no-read-memories', '--no-subagents', '--ignore-user-config',
      '--skip-git-repo-check',
      'Use only the SIO notes supplied on stdin. Do not access files, videos, or tools. Return the requested text only.',
    ];
  } else if (providerName === 'Google Antigravity') {
    executable ||= 'agy';
    args = ['--input-format', 'stream-json', '--output-format', 'stream-json', '--disable-slash-commands'];
  } else {
    throw new Error('Integrate Claude Code, Codex, or Google Antigravity before asking an assistant to respond.');
  }

  return new Promise((resolve, reject) => {
    // On Windows, npm CLI launchers use .cmd files and need the command shell;
    // real .exe programs such as the Codex app CLI should run directly.
    const useCommandShell = process.platform === 'win32' && /\.(cmd|bat)$/i.test(executable);
    const child = spawn(executable, args, {
      cwd: process.cwd(),
      windowsHide: true,
      stdio: ['pipe', 'pipe', 'pipe'],
      shell: useCommandShell,
    });
    let stdout = '';
    let stderr = '';
    let settled = false;
    const timeoutMs = Number(process.env.SIO_ASSISTANT_TIMEOUT_MS) || 180000;
    const timeout = setTimeout(() => {
      if (settled) return;
      settled = true;
      try { child.kill(); } catch {}
      const detail = formatAssistantFailure(providerName, `${providerName} did not return a response within ${Math.ceil(timeoutMs / 1000)} seconds.\n${stderr || stdout}`);
      reject(new Error(detail));
    }, timeoutMs);
    child.stdout.setEncoding('utf8');
    child.stderr.setEncoding('utf8');
    child.stdout.on('data', (chunk) => { stdout += chunk; });
    child.stderr.on('data', (chunk) => { stderr += chunk; });
    child.on('error', (error) => {
      if (settled) return;
      settled = true;
      clearTimeout(timeout);
      reject(error);
    });
    child.on('close', (code) => {
      if (settled) return;
      settled = true;
      clearTimeout(timeout);
      if (code !== 0) {
        const detail = formatAssistantFailure(providerName, stderr || stdout || `${executable} exited with code ${code}`);
        reject(new Error(detail));
        return;
      }
      try {
        if (providerName === 'Google Antigravity') {
          const rows = stdout.split(/\r?\n/).filter(Boolean);
          for (const row of rows.reverse()) {
            try {
              const payload = JSON.parse(row);
              if (payload.event === 'result' && payload.result) {
                if (payload.result.status && payload.result.status !== 'SUCCESS') {
                  throw new Error(payload.result.error || `Antigravity status: ${payload.result.status}`);
                }
                resolve(String(payload.result.response || '').trim());
                return;
              }
              if (payload.status || payload.response) {
                if (payload.status && payload.status !== 'SUCCESS') throw new Error(payload.error || `Antigravity status: ${payload.status}`);
                resolve(String(payload.response || '').trim());
                return;
              }
            } catch (parseError) {
              if (parseError?.message?.startsWith('Antigravity status:')) throw parseError;
            }
          }
          throw new Error('Google Antigravity did not return a result event.');
        }
        if (providerName === 'Codex') {
          const rows = stdout.split(/\r?\n/).filter(Boolean);
          for (const row of rows.reverse()) {
            try {
              const event = JSON.parse(row);
              const text = event.item?.text || event.item?.content?.map?.((part) => part.text).filter(Boolean).join('\n') || event.message?.content?.map?.((part) => part.text).filter(Boolean).join('\n');
              if (event.type === 'item.completed' && text) { resolve(text.trim()); return; }
              if (event.type === 'turn.completed' && event.last_agent_message) { resolve(event.last_agent_message.trim()); return; }
            } catch {}
          }
        }
      } catch (error) {
        reject(error);
        return;
      }
      resolve(stdout.trim());
    });
    const stdinPayload = providerName === 'Google Antigravity'
      ? `${JSON.stringify({ event: 'user', message: { content: `Use only the supplied SIO notes. Do not access files, videos, or tools. Return the requested text only.\n\n${prompt}` } })}\n`
      : prompt;
    child.stdin.end(stdinPayload, 'utf8');
  });
}
