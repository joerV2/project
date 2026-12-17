// Run once from Desktop after applying the branding patch.
const fs = require('node:fs');
const path = require('node:path');
const root = path.resolve(__dirname, '..');
const oldName = 'bogush-cards', newName = 'conspect-to-cards';
const npmFile = path.join(root, 'package-lock.json');
const cargoFile = path.join(root, 'src-tauri', 'Cargo.lock');
const pkg = JSON.parse(fs.readFileSync(npmFile, 'utf8'));
if (![oldName,newName].includes(pkg.name) || ![oldName,newName].includes(pkg.packages?.['']?.name)) throw Error('Unexpected package-lock.json root name');
pkg.name = newName; pkg.packages[''].name = newName;
const cargo = fs.readFileSync(cargoFile, 'utf8');
const pattern = /(^\[\[package\]\]\r?\nname = ")bogush-cards("\r?$)/gm;
const n = [...cargo.matchAll(pattern)].length;
if (n !== 1 && !(n === 0 && /^name = "conspect-to-cards"\r?$/m.test(cargo))) throw Error('Unexpected Cargo.lock root package');
if (/name = "erased-serde"\r?\nversion = "0\.4\.12"/.test(cargo)) throw Error('Cargo.lock still has the previous erased-serde version error; apply the corrected lock first');
fs.writeFileSync(npmFile, JSON.stringify(pkg,null,2)+'\n');
fs.writeFileSync(cargoFile,cargo.replace(pattern,'$1'+newName+'$2'));
console.log('Root package names updated; dependency versions and checksums preserved.');
