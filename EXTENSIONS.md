# Extensions

Every key under `extensions` in this repo's records, with a reason (STANDARD.md §4.4). `pdt check` fails a key that isn't listed here (C10).

| Key | What it holds | Source | Why it's an extension |
|---|---|---|---|
| `brfss.section` | The codebook's section or module name, e.g. "Health Status", "Calculated Variables", "Emotional Support and Life Satisfaction" | codebook (Section / Section Name) | Also a group (`metadata/groups.jsonl`); kept on the record because the questionnaire's sections change from year to year |
| `brfss.module_number` | The optional module's number (2017 on), for items in modules and for calculated variables | codebook (Module Number) | Which modules a state fields varies by state and year; the number identifies the module within its year |

The questionnaire's own numbering (section and question, "1.1"; "M11.1" in a module) is in `questions[].number`.
