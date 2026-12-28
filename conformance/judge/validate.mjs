import fs from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

// Locate gltf-validator from --node-modules, VALIDATOR_NODE_MODULES, or NODE_PATH.
function findNodeModules() {
  const argv = process.argv.slice(2);
  for (let i = 0; i < argv.length; i++) {
    if (argv[i] === '--node-modules' && argv[i + 1]) {
      return path.resolve(argv[i + 1]);
    }
  }
  if (process.env.VALIDATOR_NODE_MODULES) {
    return path.resolve(process.env.VALIDATOR_NODE_MODULES);
  }
  if (process.env.NODE_PATH) {
    const first = process.env.NODE_PATH.split(path.delimiter).find(Boolean);
    if (first) return path.resolve(first);
  }
  return null;
}

async function loadValidator() {
  const nm = findNodeModules();
  if (nm) {
    const entry = path.join(nm, 'gltf-validator', 'index.js');
    const mod = await import(pathToFileURL(entry).href);
    return mod.default || mod;
  }
  const mod = await import('gltf-validator');
  return mod.default || mod;
}

const validator = await loadValidator();

// Batch validates a list of entries given via stdin (JSON array of string paths or { path, baseDir }).
// Outputs one JSON object mapping entry.path (or string) -> { ok, errors, warnings, infos, codes, warningCodes, extUsed, extReq }.
const input = fs.readFileSync(0, 'utf8');
const items = JSON.parse(input);
const out = {};

for (const item of items) {
  const filePath = typeof item === 'string' ? item : item.path;
  const baseDir = typeof item === 'string' ? path.dirname(path.resolve(filePath)) : path.resolve(item.baseDir);
  try {
    const abs = path.resolve(filePath);
    const bytes = new Uint8Array(fs.readFileSync(abs));
    const report = await validator.validateBytes(bytes, {
      uri: abs,
      externalResourceFunction: async (uri) => {
        const decoded = decodeURIComponent(uri);
        if (decoded.includes('\0') || decoded.startsWith('/') || decoded.includes('\\')) {
          throw new Error('unsafe external URI');
        }
        const resPath = path.resolve(baseDir, decoded);
        const rel = path.relative(baseDir, resPath);
        if (rel === '..' || rel.startsWith('..' + path.sep) || path.isAbsolute(rel)) {
          throw new Error('external URI escapes asset directory');
        }
        const realBase = fs.realpathSync(baseDir);
        const realRes = fs.realpathSync(resPath);
        const realRel = path.relative(realBase, realRes);
        if (realRel === '..' || realRel.startsWith('..' + path.sep) || path.isAbsolute(realRel)) {
          throw new Error('external URI symlink escapes asset directory');
        }
        return new Uint8Array(fs.readFileSync(realRes));
      },
      maxIssues: 100,
    });
    const msgs = report.issues.messages || [];
    const numErrors = report.issues.numErrors || 0;
    const numWarnings = report.issues.numWarnings || 0;
    const numInfos = report.issues.numInfos || 0;
    const errorCodes = [...new Set(msgs.filter((m) => m.severity === 0).map((m) => m.code))];
    const warningCodes = [...new Set(msgs.filter((m) => m.severity === 1).map((m) => m.code))];
    const info = report.info || {};
    out[filePath] = {
      ok: numErrors === 0,
      errors: numErrors,
      warnings: numWarnings,
      infos: numInfos,
      codes: errorCodes,
      warningCodes,
      extUsed: info.extensionsUsed || [],
      extReq: info.extensionsRequired || [],
    };
  } catch (err) {
    out[filePath] = {
      ok: false,
      errors: 1,
      warnings: 0,
      infos: 0,
      codes: ['CRASH:' + String(err.message || err)],
      warningCodes: [],
      extUsed: [],
      extReq: [],
    };
  }
}

process.stdout.write(JSON.stringify(out));
