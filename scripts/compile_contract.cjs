const fs = require("node:fs");
const path = require("node:path");
const solc = require("solc");

const root = path.resolve(__dirname, "..");
const contract = "TuniRemitEscrow";
const filename = contract + ".sol";
const source = fs.readFileSync(path.join(root, "contracts", filename), "utf8");
const input = {
  language: "Solidity",
  sources: { [filename]: { content: source } },
  settings: {
    optimizer: { enabled: true, runs: 200 },
    evmVersion: "cancun",
    outputSelection: { "*": { "*": ["abi", "evm.bytecode.object"] } },
  },
};
const result = JSON.parse(solc.compile(JSON.stringify(input)));
for (const issue of result.errors ?? []) {
  if (issue.severity === "error") {
    console.error(issue.formattedMessage);
    process.exitCode = 1;
  }
}
if (!process.exitCode) {
  const compiled = result.contracts[filename][contract];
  fs.writeFileSync(path.join(root, "contracts", contract + ".json"), JSON.stringify({
    compiler: solc.version(), abi: compiled.abi, bytecode: "0x" + compiled.evm.bytecode.object,
  }, null, 2) + "\n");
}
