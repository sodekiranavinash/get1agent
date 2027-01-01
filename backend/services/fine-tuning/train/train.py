"""QLoRA supervised fine-tuning of a LoRA adapter.

Runs inside the Hugging Face PyTorch training container. SageMaker gives us the
hyperparameters as a JSON blob in ``SM_HPS`` and the dataset channel at
``/opt/ml/input/data/training``; we write the adapter to ``/opt/ml/model``.

Deliberate choices (see ``docs/design/fine-tuning.md`` §5):

* **QLoRA** — the base is loaded 4-bit (NF4, double quant) and frozen; only the
  LOW-RANK adapter is trained in bf16.
* **Loss on the answer only** — the prompt must not be trained on, or the model
  learns to imitate questions.
* **r = 16, fixed** — every adapter on a base must share one rank, because
  vLLM reserves memory for the highest rank present.
* **Never merge** — the adapter stays an adapter; merging is a per-tune 6–16 GB
  copy and destroys shared-GPU serving.
* **Checkpoint to /opt/ml/checkpoints** — SageMaker syncs that path to S3 and
  restores it after a Spot interruption.
"""

from __future__ import annotations

import json
import os
from glob import glob

import torch
from datasets import load_dataset
from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training
from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig
from trl import SFTConfig, SFTTrainer

INPUT_DIR = "/opt/ml/input/data/training"
CHECKPOINT_DIR = "/opt/ml/checkpoints"
MODEL_DIR = "/opt/ml/model"


def hyperparameters() -> dict:
    raw = os.environ.get("SM_HPS") or "{}"
    try:
        return json.loads(raw)
    except ValueError:
        return {}


def build_dataset(tokenizer, seq_len: int):
    files = sorted(glob(f"{INPUT_DIR}/*.jsonl"))
    if not files:
        raise SystemExit(f"no .jsonl under {INPUT_DIR}")

    def render(row: dict) -> dict:
        messages = row.get("messages")
        if not messages:  # tolerate a {prompt, completion} export
            messages = [
                {"role": "user", "content": row.get("prompt") or row.get("instruction") or ""},
                {"role": "assistant", "content": row.get("completion") or row.get("response") or ""},
            ]
        text = tokenizer.apply_chat_template(
            messages, tokenize=False, add_generation_prompt=False
        )
        return {"text": text}

    dataset = load_dataset("json", data_files={"train": files}, split="train")
    dataset = dataset.map(render, remove_columns=dataset.column_names)
    return dataset.filter(lambda row: 0 < len(row["text"]) < seq_len * 8)


def main() -> None:
    hp = hyperparameters()
    model_id = hp.get("model_id") or "Qwen/Qwen3-4B-Instruct-2507"
    seq_len = int(hp.get("seq_len") or 2048)
    max_steps = int(hp.get("max_steps") or 400)
    epochs = int(hp.get("epochs") or 1)
    rank = int(hp.get("lora_r") or 16)

    tokenizer = AutoTokenizer.from_pretrained(model_id, trust_remote_code=True)
    if tokenizer.pad_token_id is None:
        # Phi-4-mini sets pad == eos; everywhere else pad to eos so generation
        # stops rather than running to max_tokens.
        tokenizer.pad_token = tokenizer.eos_token

    quantisation = BitsAndBytesConfig(
        load_in_4bit=True,
        bnb_4bit_quant_type="nf4",
        bnb_4bit_use_double_quant=True,
        bnb_4bit_compute_dtype=torch.bfloat16,
    )
    model = AutoModelForCausalLM.from_pretrained(
        model_id,
        quantization_config=quantisation,
        device_map={"": 0},
        torch_dtype=torch.bfloat16,
        # SDPA ships with PyTorch (no flash-attn wheel needed in the DLC).
        attn_implementation=str(hp.get("attn_implementation") or "sdpa"),
    )
    model = prepare_model_for_kbit_training(model, use_gradient_checkpointing=True)
    model = get_peft_model(
        model,
        LoraConfig(
            r=rank,
            lora_alpha=int(hp.get("lora_alpha") or 32),
            lora_dropout=float(hp.get("lora_dropout") or 0.05),
            bias="none",
            task_type="CAUSAL_LM",
            # Phi-4-mini fuses QKV; the generic list silently matches nothing there.
            target_modules=_target_modules(model_id),
        ),
    )
    model.print_trainable_parameters()

    dataset = build_dataset(tokenizer, seq_len)
    if len(dataset) < 20:
        raise SystemExit("dataset too small after rendering")

    config = SFTConfig(
        output_dir=CHECKPOINT_DIR,
        per_device_train_batch_size=int(hp.get("batch_size") or 2),
        gradient_accumulation_steps=int(hp.get("grad_accum") or 8),
        learning_rate=float(hp.get("learning_rate") or 2e-4),
        lr_scheduler_type="cosine",
        warmup_ratio=0.03,
        num_train_epochs=epochs,
        max_steps=max_steps,
        max_length=seq_len,
        bf16=True,
        gradient_checkpointing=True,
        optim="paged_adamw_8bit",
        logging_steps=10,
        save_steps=100,
        save_total_limit=2,
        save_strategy="steps",
        report_to=[],
    )
    trainer = SFTTrainer(
        model=model,
        args=config,
        train_dataset=dataset,
        processing_class=tokenizer,
    )
    trainer.train()

    os.makedirs(MODEL_DIR, exist_ok=True)
    trainer.save_model(MODEL_DIR)  # writes adapter_model.safetensors + config
    tokenizer.save_pretrained(MODEL_DIR)
    with open(f"{MODEL_DIR}/run.json", "w", encoding="utf-8") as handle:
        json.dump(
            {
                "model_id": model_id,
                "revision": hp.get("base_revision"),
                "rank": rank,
                "max_steps": max_steps,
                "epochs": epochs,
                "examples": len(dataset),
                "torch": torch.__version__,
            },
            handle,
            indent=2,
        )


def _target_modules(model_id: str) -> list[str]:
    if "phi-4" in model_id.lower() or "phi3" in model_id.lower():
        # Fused projection; the usual q_proj/k_proj/v_proj names do not exist.
        return ["qkv_proj", "o_proj", "gate_up_proj", "down_proj"]
    return [
        "q_proj", "k_proj", "v_proj", "o_proj",
        "gate_proj", "up_proj", "down_proj",
    ]


if __name__ == "__main__":
    main()
