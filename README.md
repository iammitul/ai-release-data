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

## Models from official announcements

`tools/announced.py` reads the labs' own news feeds every 15 minutes and keeps `announced.json`:
new models named in launch posts, with the day they were announced. It is separate from
`catalog.json` on purpose. The rules are in `tools/official.py` and are strict: anything unsure is
only listed in the run summary. Once models.dev lists a model, its entry gets `"listed"` and the
catalog entry gets `"announced"`. To merge two names for one model, or drop a wrong entry, use
`tools/announced_alias.json` (`"our/id": "their/id"`, or `""` to drop).
Tests: `python3 tools/test_official.py && python3 tools/test_announced.py`.
