// Khronos glTF-Validator wrapper used by tests/test_glb_export.py.
// Install once: (cd tests && npm install) — then Node resolves it from tests/node_modules.
// Alternatively export GLTF_VALIDATOR_PATH=/dir/containing/node_modules/gltf-validator.
// Usage: node tests/validate_glb.cjs /path/to/motion.glb
const fs = require('fs');
const path = require('path');

function load() {
  try {
    return require('gltf-validator');
  } catch (error) {
    if (process.env.GLTF_VALIDATOR_PATH) {
      return require(path.join(process.env.GLTF_VALIDATOR_PATH, 'node_modules/gltf-validator'));
    }
    console.error('gltf-validator not found: run `npm install` in tests/ or set GLTF_VALIDATOR_PATH');
    process.exit(2);
  }
}

const validator = load();
const target = process.argv[2];
if (!target) {
  console.error('usage: node validate_glb.cjs <file.glb>');
  process.exit(2);
}
validator
  .validateBytes(new Uint8Array(fs.readFileSync(target)), { uri: target })
  .then((report) => {
    console.log(JSON.stringify({
      errors: report.issues.numErrors,
      warnings: report.issues.numWarnings,
      infos: report.issues.numInfos,
      hints: report.issues.numHints,
    }));
    for (const message of report.issues.messages) {
      console.log(message.severity, message.code, message.pointer, message.message);
    }
    process.exit(report.issues.numErrors ? 1 : 0);
  })
  .catch((error) => {
    console.error('VALIDATOR CRASH', error);
    process.exit(1);
  });
