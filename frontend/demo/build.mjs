// Puts the demo together: node demo/build.mjs OUT_DIR   (run `vite build --base=./` into OUT_DIR first)
import { cpSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const out = process.argv[2];
if (!out) throw new Error('Which folder?');
cpSync(join(here, 'demo.js'), join(out, 'demo.js'));
cpSync(join(here, 'tape.json'), join(out, 'tape.json'));
const page = readFileSync(join(out, 'index.html'), 'utf8');
if (!page.includes('<script type="module"')) throw new Error('The built page has no app in it.');
writeFileSync(join(out, 'index.html'), page.replace('<script type="module"', '<script src="./demo.js"></script>\n    <script type="module"')
  .replace('</title>', '</title>\n    <meta name="description" content="HERMES: AI agents that fix vulnerable packages and prove each fix. A recorded demo on real open-source projects." />'));
writeFileSync(join(out, '.nojekyll'), '');
