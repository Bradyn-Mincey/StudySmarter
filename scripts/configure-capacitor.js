const fs = require("fs");
const path = require("path");

const root = path.resolve(__dirname, "..");
const configPath = path.join(root, "capacitor.config.json");
const appUrl = process.env.STUDYSMARTER_URL;

const config = JSON.parse(fs.readFileSync(configPath, "utf8"));

if (appUrl) {
  let parsed;
  try {
    parsed = new URL(appUrl);
  } catch {
    throw new Error("STUDYSMARTER_URL must be a valid HTTPS URL.");
  }
  if (parsed.protocol !== "https:") {
    throw new Error("STUDYSMARTER_URL must use HTTPS.");
  }
  config.server = {
    ...config.server,
    url: parsed.toString()
  };
} else {
  delete config.server.url;
  console.warn(
    "STUDYSMARTER_URL is not set. Android config will use the local dist page."
  );
}

fs.writeFileSync(configPath, JSON.stringify(config, null, 2) + "\n");
