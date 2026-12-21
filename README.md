# Sample data

Sample JSON datasets for testing parsers and feed readers.

- `catalog.json`, `models.json`: a model list built from the open source
  models.dev catalog (https://github.com/anomalyco/models.dev, MIT license).
- The `feeds` branch holds generated lists built by the scripts in `tools/`.

The files change often and have no stable format. Don't rely on them.

## Models added by hand

`tools/manual_models.json` lists confirmed releases that models.dev doesn't have yet, usually
partner-only models (for example Gemini Titanium and GPT-Ada). They go into `catalog.json` only.
Each entry steps aside by itself once models.dev lists the same model, and the run log then says
it can be deleted from the file. Only add a model with an official announcement link.
