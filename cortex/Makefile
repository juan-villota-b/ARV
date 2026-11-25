PYTHON ?= python3
RUN ?= runs/cortex-v4-lite
TRAIN_RUN ?= runs/cortex-v4-lite-repro
EVAL_OUT ?= runs/cortex-v4-lite-eval/metrics.json
DATA := data/generated/dataset-v4-lite.jsonl
DATA_GZ := $(DATA).gz

.PHONY: data test repl eval train corpus sanity clean

data: $(DATA)

$(DATA): $(DATA_GZ)
	gunzip -c $< > $@

test:
	$(PYTHON) -m unittest discover -s tests -q

repl: data
	$(PYTHON) -m src.model.repl --run $(RUN)

sanity:
	$(PYTHON) -m src.model.sanity --run $(RUN)

eval: data
	mkdir -p $(dir $(EVAL_OUT))
	$(PYTHON) -m src.model.evaluate --run $(RUN) --out $(EVAL_OUT)

train: data
	$(PYTHON) -m src.model.train --run $(TRAIN_RUN) --seed 2026

corpus:
	$(PYTHON) -m src.corpus.build --strict

clean:
	rm -f $(DATA)
