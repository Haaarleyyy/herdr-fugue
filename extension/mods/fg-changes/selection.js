// Modified for FUGUE Desktop 1.5.0 · Herdr Chinese layout and desktop integration.
// Match whole path components, including nested project folders. Paths from
// porcelain -z are unquoted and must never be interpreted as Git patterns.
const local = /^(?:\.aris|\.herdr-flow|\.git|\.env(?:\..*)?|\.npmrc|\.netrc|\.pypirc|\.ssh|id_(?:rsa|dsa|ed25519|ecdsa)|.*\.(?:pem|p12|pfx|key)|credentials\.json|secrets?\.(?:json|ya?ml|toml))$/i;
export function protectedPath(path) {
  return !path || /[\u0000-\u001f\u007f\ufffd]/.test(path) ||
    path.split("/").some(p=>!p || p===".." || p==="." || local.test(p));
}
export function commitSteps(files, selected, message) {
  const chosen=files.filter(f=>selected.has(f.path));
  if (!chosen.length || chosen.length!==selected.size || !message.trim() ||
      chosen.some(f=>f.status==="U" || protectedPath(f.path))) throw new Error("请重新勾选可提交的文件");
  const steps=[], fresh=chosen.filter(f=>f.fresh).map(f=>f.path);
  if(fresh.length) steps.push(["--literal-pathspecs","add","--intent-to-add","--",...fresh]);
  steps.push(["--literal-pathspecs","commit","--only","-m",message.trim(),"--",...chosen.map(f=>f.path)]);
  return steps;
}
