// Khronos glTF-Validator wrapper.  Install once:
//   (cd .scratch/video-to-glb-v1/research/probe && npm i --no-save gltf-validator)
// or point GLTF_VALIDATOR_PATH at a directory that contains node_modules/gltf-validator.
// Usage: node validate.cjs /path/to/motion.glb
const fs = require('fs');
function load() {
  try { return require('gltf-validator'); } catch (e) {
    if (process.env.GLTF_VALIDATOR_PATH) {
      return require(require('path').join(process.env.GLTF_VALIDATOR_PATH, 'node_modules/gltf-validator'));
    }
    console.error('gltf-validator not found: npm i --no-save gltf-validator');
    process.exit(2);
  }
}
const validator = load();
const path = process.argv[2];
validator.validateBytes(new Uint8Array(fs.readFileSync(path)), { uri: path })
  .then((r) => {
    console.log(JSON.stringify({ errors: r.issues.numErrors, warnings: r.issues.numWarnings,
      infos: r.issues.numInfos, hints: r.issues.numHints }));
    for (const m of r.issues.messages) console.log(m.severity, m.code, m.pointer, m.message);
    process.exit(r.issues.numErrors ? 1 : 0);
  })
  .catch((e) => { console.error('VALIDATOR CRASH', e); process.exit(1); });
