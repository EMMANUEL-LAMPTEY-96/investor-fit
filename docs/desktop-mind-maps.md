# Desktop mind maps

The desktop workbench is for financial modelling, valuation, analysis and
brainstorming. It does not perform investor matching; matching remains in the
Claude plugin/skill.

`investor_fit/mindmaps.py` builds five deterministic maps from existing
evidence, extraction, model-input, model and valuation outputs:

- Company: revenue engine, cost base, assets, capital structure, evidence.
- Model: drivers, normalised history, three statements, integrity checks.
- Valuation: methods, weighted range, DCF mechanics, scenarios, reverse DCF.
- Brainstorm: questions, hypotheses, evidence to seek and reviewer decisions.
- Issues: extraction, evidence, model and valuation flags plus missing evidence.

Material nodes carry references such as an evidence document and page, a model
path, or a valuation path where available. Brainstorm nodes are explicitly
questions or decisions, not facts.

The fictional demo writes:

- `mind-maps.html`: self-contained interactive viewer with tabs, search,
  expand/collapse and a node reference inspector.
- `mind-maps.md`: Mermaid mind maps plus a referenced outline.
- `mind-maps.json`: the complete node tree for other local tools.

Run it with `python -m investor_fit.demo --out demo-output`, then open
`demo-output/mind-maps.html` locally.
