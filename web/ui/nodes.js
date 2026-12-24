export function folder(node) {
  return node.type === "dir" || node.type === "bundle";
}

export function errorLabel(node) {
  return / \(errno (1|13)\)$/.test(node.error) ? "accessDenied" : "scanError";
}
