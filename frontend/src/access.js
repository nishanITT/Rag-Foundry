export function canRoleOpen(role, page) {
  if (role === "End User") return ["Overview", "Retrieval"].includes(page);
  if (role === "Platform Manager")
    return ["Overview", "Retrieval", "Configuration"].includes(page);
  return page !== "Configuration";
}
