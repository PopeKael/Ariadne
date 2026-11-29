'use strict';

const path = require('node:path');
const fs = require('node:fs');

const inputFileIndex = process.argv.indexOf('--input-file');
const inputFile = inputFileIndex >= 0 ? process.argv[inputFileIndex + 1] : null;
const rootArgument = inputFileIndex >= 0 ? process.argv[inputFileIndex + 2] : process.argv[2];
const root = path.resolve(rootArgument || '');

const deny = (reason) => {
  process.stdout.write(JSON.stringify({
    hookSpecificOutput: {
      permissionDecision: 'deny',
      permissionDecisionReason: reason,
    },
  }));
  process.exit(0);
};

const inside = (candidate) => {
  if (typeof candidate !== 'string' || !candidate.trim()) return false;
  const resolved = path.resolve(root, candidate);
  const relative = path.relative(root, resolved);
  return relative !== '' && relative !== '..' && !relative.startsWith(`..${path.sep}`) && !path.isAbsolute(relative);
};

const insideOrRoot = (candidate) => {
  if (candidate === undefined || candidate === null || candidate === '' || candidate === '.') return true;
  if (typeof candidate !== 'string') return false;
  const resolved = path.resolve(root, candidate);
  if (resolved.toLowerCase() === root.toLowerCase()) return true;
  return inside(candidate);
};

const hasTraversal = (token) => {
  if (typeof token !== 'string') return false;
  return token.split(/[\\/]/).includes('..');
};

const splitShellTokens = (segment) => {
  const tokens = [];
  let current = '';
  let quote = null;
  for (let i = 0; i < segment.length; i += 1) {
    const ch = segment[i];
    if (quote) {
      if (ch === quote) {
        quote = null;
      } else {
        current += ch;
      }
      continue;
    }
    if (ch === '"' || ch === "'") {
      quote = ch;
      continue;
    }
    if (/\s/.test(ch)) {
      if (current) {
        tokens.push(current);
        current = '';
      }
      continue;
    }
    current += ch;
  }
  if (quote) return null;
  if (current) tokens.push(current);
  return tokens;
};

const splitCommandChain = (command) => {
  const segments = [];
  let current = '';
  let quote = null;
  for (let i = 0; i < command.length; i += 1) {
    const ch = command[i];
    if (quote) {
      if (ch === quote) quote = null;
      current += ch;
      continue;
    }
    if (ch === '"' || ch === "'") {
      quote = ch;
      current += ch;
      continue;
    }
    if (ch === '`' || (ch === '$' && command[i + 1] === '(')) {
      return null;
    }
    if (ch === '|' && command[i + 1] !== '|') {
      return null;
    }
    if (ch === '>' || ch === '<') {
      // Allow benign `2>&1` at the end of a segment; reject file redirections.
      const tail = command.slice(i);
      if (/^2>&1(?:\s|$)/.test(tail)) {
        i += 3;
        continue;
      }
      return null;
    }
    if ((ch === '&' && command[i + 1] === '&') || (ch === ';' )) {
      if (current.trim()) segments.push(current.trim());
      current = '';
      if (ch === '&') i += 1;
      continue;
    }
    if (ch === '&') return null;
    current += ch;
  }
  if (quote) return null;
  if (current.trim()) segments.push(current.trim());
  return segments;
};

const matchesConfiguredExecutable = (candidate, configured, bareNames) => {
  if (!candidate) return false;
  const base = path.basename(candidate).toLowerCase();
  if (bareNames.includes(base) && !path.isAbsolute(candidate) && !candidate.includes('\\') && !candidate.includes('/')) {
    return true;
  }
  if (configured && path.isAbsolute(configured)) {
    try {
      return path.resolve(candidate).toLowerCase() === path.resolve(configured).toLowerCase();
    } catch (_) {
      return false;
    }
  }
  return false;
};

const validateShellSegment = (segment) => {
  const tokens = splitShellTokens(segment);
  if (!tokens || tokens.length === 0) {
    return 'Shell command could not be parsed safely.';
  }
  const exe = tokens[0];
  const args = tokens.slice(1);
  if (args.some((arg) => hasTraversal(arg))) {
    return 'Shell arguments cannot traverse outside the assigned Ariadne workspace.';
  }
  const configuredPython = String(process.env.ARIADNE_QWEN_PYTHON || '').trim();
  const configuredNode = String(process.env.ARIADNE_QWEN_NODE || '').trim();

  if (matchesConfiguredExecutable(exe, configuredPython, ['python', 'python.exe', 'python3', 'python3.exe'])) {
    if (args.length === 0) return 'Python execution requires a workspace script or test module.';
    if (args[0] === '-c' || args[0] === '-e' || args[0].startsWith('--')) {
      return 'Inline Python code execution is disabled; write a file inside the workspace and run it.';
    }
    if (args[0] === '-m') {
      const moduleName = String(args[1] || '');
      if (!['unittest', 'pytest', 'py_compile'].includes(moduleName)) {
        return `Python module '${moduleName}' is not allowlisted for autonomous execution.`;
      }
      for (const rest of args.slice(2)) {
        if (rest.startsWith('-')) continue;
        if (moduleName === 'unittest' && rest === 'discover') continue;
        if (path.isAbsolute(rest) && !inside(rest)) {
          return 'Python test target must stay inside the assigned workspace.';
        }
      }
      return null;
    }
    const script = args[0];
    if (!script.toLowerCase().endsWith('.py') || !inside(script)) {
      return 'Only Python (.py) scripts inside the assigned workspace may be executed.';
    }
    for (const extra of args.slice(1)) {
      if (path.isAbsolute(extra) && !inside(extra)) {
        return 'Python script arguments cannot reference paths outside the assigned workspace.';
      }
    }
    return null;
  }

  if (matchesConfiguredExecutable(exe, configuredNode, ['node', 'node.exe'])) {
    if (args.length === 0) return 'Node.js execution requires --check, --test, or a workspace JS file.';
    if (['-e', '--eval', '-p', '--print'].includes(args[0])) {
      return 'Inline Node.js eval is disabled; write a file inside the workspace and run it.';
    }
    if (args[0] === '--check') {
      const target = args[1];
      if (!target || !/\.(?:js|mjs|cjs)$/i.test(target) || !inside(target)) {
        return 'node --check requires a JavaScript file inside the assigned workspace.';
      }
      return null;
    }
    if (args[0] === '--test') {
      for (const target of args.slice(1)) {
        if (target.startsWith('-')) continue;
        if (!inside(target)) {
          return 'node --test targets must remain inside the assigned workspace.';
        }
      }
      return null;
    }
    const script = args[0];
    if (!/\.(?:js|mjs|cjs)$/i.test(script) || !inside(script)) {
      return 'Only JavaScript (.js/.mjs/.cjs) scripts inside the assigned workspace may be executed.';
    }
    for (const extra of args.slice(1)) {
      if (path.isAbsolute(extra) && !inside(extra)) {
        return 'Node.js script arguments cannot reference paths outside the assigned workspace.';
      }
    }
    return null;
  }

  const baseExe = path.basename(exe).toLowerCase();
  if (['npm', 'npm.cmd'].includes(baseExe) && fs.existsSync(path.join(root, 'package.json'))) {
    const joined = args.join(' ').toLowerCase();
    if (['test', 'run test', 'run check', 'run build'].includes(joined)) return null;
  }
  if (baseExe === 'cargo' && fs.existsSync(path.join(root, 'Cargo.toml'))) {
    if (args[0] === 'test' || args[0] === 'check') return null;
  }

  return `Command '${exe}' is not permitted in the workspace-contained execution sandbox. Use Python, Node.js, or workspace tests.`;
};

const evaluate = (raw) => {
  try {
    const event = JSON.parse(raw);
    const input = event.tool_input && typeof event.tool_input === 'object' ? event.tool_input : {};
    const tool = String(event.tool_name || '').toLowerCase();

    if (!root || !insideOrRoot(String(event.cwd || ''))) {
      return deny('Qwen Code tool rejected: session cwd does not match the assigned Ariadne workspace.');
    }

    if (['read_file', 'write_file', 'edit', 'replace', 'notebook_edit'].includes(tool)) {
      const filePath = input.file_path ?? input.path ?? input.absolute_path;
      if (typeof filePath !== 'string' || !inside(filePath)) {
        return deny(
          `Qwen Code tool rejected: file path '${String(filePath || '')}' is missing or outside the assigned Ariadne workspace root '${root}'. Use an exact path under '${root}'.`
        );
      }
    } else if (['list_directory', 'glob', 'grep_search'].includes(tool)) {
      const target = input.path ?? input.directory_path ?? input.dir_path ?? '.';
      const pattern = input.pattern ?? input.glob_pattern ?? '';
      if (typeof target !== 'string' || !insideOrRoot(target) || (typeof pattern === 'string' && (path.isAbsolute(pattern) || hasTraversal(pattern)))) {
        return deny('Qwen Code tool rejected: directory or search pattern escapes the assigned Ariadne workspace.');
      }
    } else if (tool === 'run_shell_command') {
      const dirCandidate = input.directory !== undefined ? input.directory : input.cwd;
      if (dirCandidate !== undefined && !insideOrRoot(String(dirCandidate || ''))) {
        return deny('Qwen Code tool rejected: shell command directory escapes the assigned Ariadne workspace.');
      }
      const command = String(input.command || '').trim();
      if (!command) {
        return deny('Qwen Code tool rejected: empty shell command.');
      }
      const segments = splitCommandChain(command);
      if (!segments || segments.length === 0 || segments.length > 6) {
        return deny('Qwen Code tool rejected: unsupported shell redirection, pipe, or command chain.');
      }
      for (const segment of segments) {
        const error = validateShellSegment(segment);
        if (error) {
          return deny(`Qwen Code tool rejected: ${error}`);
        }
      }
    } else {
      return deny(`Qwen Code tool rejected: tool '${tool || '(unnamed)'}' is not enabled for this workspace.`);
    }

    process.stdout.write(JSON.stringify({ hookSpecificOutput: { permissionDecision: 'allow' } }));
  } catch (error) {
    deny(`Qwen Code tool rejected: guard error (${error.message}).`);
  }
};

if (inputFile) {
  evaluate(fs.readFileSync(inputFile, 'utf8'));
} else {
  let raw = '';
  process.stdin.setEncoding('utf8');
  process.stdin.on('data', (chunk) => { raw += chunk; });
  process.stdin.on('end', () => evaluate(raw));
}
