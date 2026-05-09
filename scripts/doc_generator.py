#!/usr/bin/env python3
"""
╔══════════════════════════════════════════════════════════════╗
║           Smart Documentation Generator  v1.0               ║
║           Powered by Claude (Anthropic) or Ollama (Local)   ║
╠══════════════════════════════════════════════════════════════╣
║  Scans a source repository, intelligently chunks the         ║
║  codebase by module, generates professional HTML             ║
║  documentation via LLM, and uploads the result to a          ║
║  versioned S3 bucket.                                        ║
║                                                              ║
║  Schedule : Every 6 months via GitHub Actions                ║
╚══════════════════════════════════════════════════════════════╝

Environment Variables
─────────────────────
  LLM_MODE                local | claude        (default: claude)

  -- When LLM_MODE=claude --
  ANTHROPIC_API_KEY       Anthropic API key     (required)

  -- When LLM_MODE=local --
  OLLAMA_MODEL            Model name            (default: llama3)
  OLLAMA_URL              Ollama endpoint       (default: http://localhost:11434/api/generate)

  -- Always required --
  AWS_ACCESS_KEY_ID       AWS access key        (required)
  AWS_SECRET_ACCESS_KEY   AWS secret key        (required)
  S3_BUCKET               Target S3 bucket      (required)
  AWS_REGION              AWS region            (default: us-east-1)
  REPO_PATH               Repo root path        (default: current dir)
  PROJECT_NAME            Display name          (default: Apache Fineract)
"""

import os
import sys
import time
import logging
import json
import urllib.request
from pathlib import Path
from datetime import datetime
from dataclasses import dataclass, field
from typing import Optional

import anthropic
import boto3
from botocore.exceptions import ClientError


# ──────────────────────────────────────────────────────────────
#  LOGGING
# ──────────────────────────────────────────────────────────────

def setup_logger(name: str) -> logging.Logger:
    logger = logging.getLogger(name)
    if logger.handlers:
        return logger
    logger.setLevel(logging.INFO)
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter(
        fmt="%(asctime)s │ %(levelname)-8s │ %(name)-18s │ %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S"
    ))
    logger.addHandler(handler)
    return logger


log = setup_logger("doc_generator")


# ──────────────────────────────────────────────────────────────
#  CONFIGURATION
# ──────────────────────────────────────────────────────────────

@dataclass
class Config:
    """All runtime settings resolved from environment variables."""

    # ── LLM Mode ───────────────────────────────────────────────
    llm_mode: str = field(
        default_factory=lambda: os.environ.get("LLM_MODE", "claude").lower()
    )

    # ── Anthropic (used when llm_mode=claude) ──────────────────
    anthropic_api_key: str = field(
        default_factory=lambda: os.environ.get("ANTHROPIC_API_KEY", "")
    )
    claude_model: str = "claude-sonnet-4-20250514"
    max_tokens_response: int = 4_096

    # ── Ollama (used when llm_mode=local) ──────────────────────
    ollama_url: str = field(
        default_factory=lambda: os.environ.get(
            "OLLAMA_URL", "http://localhost:11434/api/generate"
        )
    )
    ollama_model: str = field(
        default_factory=lambda: os.environ.get("OLLAMA_MODEL", "llama3")
    )

    # ── AWS ────────────────────────────────────────────────────
    aws_region: str = field(
        default_factory=lambda: os.environ.get("AWS_REGION", "us-east-1")
    )
    s3_bucket: str = field(
        default_factory=lambda: os.environ.get("S3_BUCKET", "")
    )

    # ── Repository ─────────────────────────────────────────────
    repo_path: Path = field(
        default_factory=lambda: Path(os.environ.get("REPO_PATH", "."))
    )
    project_name: str = field(
        default_factory=lambda: os.environ.get("PROJECT_NAME", "Apache Fineract")
    )
    project_description: str = "Open-Source Core Banking Platform"

    # ── Chunking ───────────────────────────────────────────────
    max_tokens_per_chunk: int = 80_000
    chars_per_token: int = 4

    # ── File Filtering ─────────────────────────────────────────
    include_extensions: tuple = (
        ".java", ".kt", ".py", ".js", ".ts",
        ".xml", ".yml", ".yaml", ".properties", ".md"
    )
    exclude_dirs: tuple = (
        "target", "build", ".git", ".github", "node_modules",
        ".mvn", "__pycache__", ".idea", "dist", "out"
    )
    exclude_name_patterns: tuple = (
        "Test.java", "Spec.java", "IT.java",
        "test", "generated", "mock"
    )
    max_file_size_kb: int = 100

    # ── S3 Output ──────────────────────────────────────────────
    s3_prefix: str = field(
        default_factory=lambda: f"docs/{datetime.now().strftime('%Y-%m-%d')}"
    )

    # ──────────────────────────────────────────────────────────
    def validate(self) -> None:
        """Raise ValueError listing all missing configuration."""
        errors = []

        if self.llm_mode not in ("claude", "local"):
            errors.append(
                f"LLM_MODE must be 'claude' or 'local', got: '{self.llm_mode}'"
            )

        if self.llm_mode == "claude" and not self.anthropic_api_key:
            errors.append(
                "ANTHROPIC_API_KEY is not set (required when LLM_MODE=claude)"
            )

        if not self.s3_bucket:
            errors.append("S3_BUCKET is not set")

        if not self.repo_path.exists():
            errors.append(f"REPO_PATH does not exist: {self.repo_path}")

        if errors:
            raise ValueError(
                "Configuration errors:\n  • " + "\n  • ".join(errors)
            )


# ──────────────────────────────────────────────────────────────
#  FILE SCANNER
# ──────────────────────────────────────────────────────────────

@dataclass
class ModuleFiles:
    """Represents one top-level module and its relevant source files."""
    name : str
    path : Path
    files: list

    @property
    def file_count(self) -> int:
        return len(self.files)

    @property
    def display_name(self) -> str:
        return self.name.replace("-", " ").replace("_", " ").title()


class FileScanner:
    """
    Walks the repository root and groups eligible files under their
    top-level directory (= module). Files at root are grouped under '_root'.
    """

    def __init__(self, config: Config):
        self.config = config
        self.logger = setup_logger("FileScanner")

    def _is_excluded(self, path: Path) -> bool:
        path_str = str(path).lower()
        for part in path.parts:
            if part in self.config.exclude_dirs:
                return True
        for pattern in self.config.exclude_name_patterns:
            if pattern.lower() in path_str:
                return True
        return False

    def _is_eligible(self, path: Path) -> bool:
        if path.suffix not in self.config.include_extensions:
            return False
        try:
            if path.stat().st_size > self.config.max_file_size_kb * 1024:
                return False
        except OSError:
            return False
        return True

    def scan(self) -> list:
        repo   = self.config.repo_path
        bucket: dict = {}

        for item in sorted(repo.iterdir()):
            if item.is_dir() and item.name not in self.config.exclude_dirs:
                bucket[item.name] = []
        bucket["_root"] = []

        scanned = 0
        for path in sorted(repo.rglob("*")):
            if not path.is_file():
                continue
            if self._is_excluded(path):
                continue
            if not self._is_eligible(path):
                continue

            try:
                relative = path.relative_to(repo)
                top_dir  = relative.parts[0] if len(relative.parts) > 1 else "_root"
                bucket.setdefault(top_dir, []).append(path)
                scanned += 1
            except ValueError:
                continue

        modules = [
            ModuleFiles(
                name  = name,
                path  = repo / name if name != "_root" else repo,
                files = files
            )
            for name, files in bucket.items()
            if files
        ]

        self.logger.info(
            f"Scan complete — {len(modules)} modules, {scanned} eligible files"
        )
        return modules


# ──────────────────────────────────────────────────────────────
#  CHUNKER
# ──────────────────────────────────────────────────────────────

class Chunker:
    """
    Reads each file in a module and packs them into string chunks
    that stay within the configured token budget.
    """

    SEPARATOR = "\n" + ("─" * 60) + "\n"

    def __init__(self, config: Config):
        self.config    = config
        self.max_chars = config.max_tokens_per_chunk * config.chars_per_token

    def chunk_module(self, module: ModuleFiles) -> list:
        chunks        = []
        current_parts = []
        current_size  = 0

        for file_path in module.files:
            try:
                content = file_path.read_text(encoding="utf-8", errors="replace")
            except Exception as exc:
                log.warning(f"Cannot read {file_path}: {exc}")
                continue

            header = (
                f"{self.SEPARATOR}"
                f"FILE : {file_path.name}\n"
                f"PATH : {file_path}\n"
                f"{self.SEPARATOR}"
            )
            entry     = header + content
            entry_len = len(entry)

            # Truncate single file if it exceeds the full budget
            if entry_len > self.max_chars:
                entry     = entry[: self.max_chars]
                entry_len = self.max_chars

            # Flush current chunk if adding this file would overflow
            if current_size + entry_len > self.max_chars and current_parts:
                chunks.append("".join(current_parts))
                current_parts = []
                current_size  = 0

            current_parts.append(entry)
            current_size += entry_len

        if current_parts:
            chunks.append("".join(current_parts))

        return chunks


# ──────────────────────────────────────────────────────────────
#  LLM CLIENT  ── supports Claude (cloud) and Ollama (local)
# ──────────────────────────────────────────────────────────────

class LLMClient:
    """
    Unified LLM client that routes calls to either:
      • Claude API  (Anthropic) — set LLM_MODE=claude
      • Ollama      (local)     — set LLM_MODE=local

    Switching between modes requires only changing the LLM_MODE
    environment variable — no code changes needed.
    """

    MAX_RETRIES  = 3
    RETRY_DELAYS = [10, 30, 60]     # seconds between retries

    def __init__(self, config: Config):
        self.config = config
        self.mode   = config.llm_mode
        self.logger = setup_logger("LLMClient")

        self.calls_made          = 0
        self.total_input_tokens  = 0
        self.total_output_tokens = 0

        if self.mode == "claude":
            self._anthropic = anthropic.Anthropic(
                api_key=config.anthropic_api_key
            )
            self.logger.info(
                f"LLM mode → Claude API  (model: {config.claude_model})"
            )
        else:
            self._anthropic = None
            self.logger.info(
                f"LLM mode → Local Ollama "
                f"(model: {config.ollama_model}  url: {config.ollama_url})"
            )

    # ── internal router ───────────────────────────────────────
    def _call(self, system_prompt: str, user_prompt: str) -> str:
        if self.mode == "local":
            return self._call_ollama(system_prompt, user_prompt)
        return self._call_claude(system_prompt, user_prompt)

    # ── Ollama (local, free) ──────────────────────────────────
    def _call_ollama(self, system_prompt: str, user_prompt: str) -> str:
        """
        Calls a locally running Ollama instance.
        Prerequisites:
          ollama serve                        # start the server
          ollama pull llama3                  # download the model
        """
        combined_prompt = f"{system_prompt}\n\n{user_prompt}"
        payload = json.dumps({
            "model" : self.config.ollama_model,
            "prompt": combined_prompt,
            "stream": False
        }).encode("utf-8")

        for attempt in range(self.MAX_RETRIES):
            try:
                req = urllib.request.Request(
                    self.config.ollama_url,
                    data    = payload,
                    headers = {"Content-Type": "application/json"},
                    method  = "POST"
                )
                with urllib.request.urlopen(req, timeout=180) as resp:
                    result = json.loads(resp.read().decode("utf-8"))
                    self.calls_made += 1
                    return result.get("response", "")

            except urllib.error.URLError as exc:
                if attempt < self.MAX_RETRIES - 1:
                    delay = self.RETRY_DELAYS[attempt]
                    self.logger.warning(
                        f"Ollama unreachable ({exc}) — retrying in {delay}s "
                        f"(attempt {attempt + 1}/{self.MAX_RETRIES})\n"
                        f"  Ensure Ollama is running : ollama serve\n"
                        f"  Ensure model is pulled   : "
                        f"ollama pull {self.config.ollama_model}"
                    )
                    time.sleep(delay)
                else:
                    self.logger.error(
                        "Ollama is not reachable after all retries.\n"
                        f"  Run: ollama serve\n"
                        f"  Run: ollama pull {self.config.ollama_model}"
                    )
                    raise

            except Exception as exc:
                self.logger.error(f"Ollama unexpected error: {exc}")
                raise

        raise RuntimeError("Exhausted all Ollama retry attempts.")

    # ── Claude API (cloud, production) ───────────────────────
    def _call_claude(self, system_prompt: str, user_prompt: str) -> str:
        for attempt in range(self.MAX_RETRIES):
            try:
                response = self._anthropic.messages.create(
                    model      = self.config.claude_model,
                    max_tokens = self.config.max_tokens_response,
                    system     = system_prompt,
                    messages   = [{"role": "user", "content": user_prompt}],
                )
                self.calls_made          += 1
                self.total_input_tokens  += response.usage.input_tokens
                self.total_output_tokens += response.usage.output_tokens
                return response.content[0].text

            except anthropic.RateLimitError:
                if attempt < self.MAX_RETRIES - 1:
                    delay = self.RETRY_DELAYS[attempt]
                    self.logger.warning(
                        f"Rate limit hit — waiting {delay}s before retry "
                        f"(attempt {attempt + 1}/{self.MAX_RETRIES})"
                    )
                    time.sleep(delay)
                else:
                    self.logger.error("Rate limit persists after all retries.")
                    raise

            except anthropic.APIStatusError as exc:
                self.logger.error(
                    f"Claude API error {exc.status_code}: {exc.message}"
                )
                raise

        raise RuntimeError("Exhausted all Claude API retry attempts.")

    @property
    def total_tokens(self) -> int:
        return self.total_input_tokens + self.total_output_tokens

    # ── module documentation prompt ──────────────────────────
    def generate_module_docs(
        self,
        module_name : str,
        chunk       : str,
        chunk_index : int,
        total_chunks: int,
    ) -> str:
        system = """You are a principal software architect and technical writer.
Your sole task is to produce professional HTML documentation for a source code module.

Rules:
  • Return ONLY a valid HTML fragment — no <html>, <head>, or <body> tags.
  • Every claim must be grounded in the actual code provided.
  • Use precise, developer-focused language. No marketing fluff.
  • Structure content with <h3>, <h4>, <p>, <table>, <ul> as appropriate.
  • Wrap class or method names in <code> tags.
  • Use the CSS class 'info-table' on tables.
  • Use the CSS class 'highlight-box' on important architectural notes.
"""

        user = f"""Document the '{module_name}' module.
Chunk {chunk_index} of {total_chunks}.

{'─'*60}
SOURCE CODE
{'─'*60}
{chunk}
{'─'*60}

Cover in order:
1. Module responsibility (2-3 sentences — what problem it solves)
2. Key classes / components — table: Class | Role | Notes
3. Important public methods or REST endpoints
4. External dependencies and integration points
5. Configuration properties (if any)
6. Architectural patterns or constraints worth noting
"""
        return self._call(system, user)

    # ── final synthesis prompt ────────────────────────────────
    def synthesize_final_html(
        self,
        project_name       : str,
        project_description: str,
        module_entries     : dict,
        generated_at       : str,
    ) -> str:
        system = """You are a senior technical writer building an enterprise documentation website.
Return a COMPLETE, STANDALONE HTML file with ALL CSS and JS embedded inline.
Do NOT reference any external CDN, font, or stylesheet.
The design must look polished and professional — comparable to Stripe or ReadTheDocs.
"""

        module_toc = "\n".join(
            f'  <li><a href="#{name}">'
            f'{name.replace("-"," ").replace("_"," ").title()}</a></li>'
            for name in module_entries
        )
        all_sections = "\n\n".join(module_entries.values())

        user = f"""Build a complete documentation HTML page for the project below.

Project : {project_name}
Purpose : {project_description}
Generated: {generated_at}

REQUIRED PAGE STRUCTURE:

1. Fixed left sidebar (260 px):
   - Project name at top
   - Navigation anchor links to each module section
   - "Generated on {generated_at}" at bottom

2. Main content area:
   - Hero banner: project name, description, generation date
   - Table of Contents (linked list)
   - Each module section from the CONTENT block below
   - Footer: "Generated by Smart Doc Generator · {generated_at}"

3. Inline CSS:
   - Sidebar   : #1e293b (dark slate)
   - Content   : #ffffff
   - Accent    : #3b82f6 (blue)
   - Body font : system-ui, -apple-system, sans-serif
   - Code font : SFMono-Regular, Consolas, monospace
   - Tables    : class 'info-table' — striped rows, thin borders
   - Highlight : class 'highlight-box' — left blue border, light blue bg
   - scroll-behavior: smooth on <html>
   - Responsive: sidebar collapses on narrow screens

4. Inline JS:
   - Highlight active sidebar link on scroll
   - Back-to-top button (appears after scrolling 300 px)

TOC ENTRIES:
<ul>
{module_toc}
</ul>

CONTENT:
{all_sections}
"""
        return self._call(system, user)


# ──────────────────────────────────────────────────────────────
#  S3 UPLOADER
# ──────────────────────────────────────────────────────────────

class S3Uploader:
    """
    Uploads the finished HTML and a JSON metadata sidecar to S3
    under a date-stamped prefix, enabling versioned run history.
    """

    def __init__(self, config: Config):
        self.config = config
        self.s3     = boto3.client("s3", region_name=config.aws_region)
        self.logger = setup_logger("S3Uploader")

    def _put(self, key: str, body: bytes, content_type: str) -> None:
        self.s3.put_object(
            Bucket       = self.config.s3_bucket,
            Key          = key,
            Body         = body,
            ContentType  = content_type,
            CacheControl = "max-age=86400",
        )
        self.logger.info(f"Uploaded → s3://{self.config.s3_bucket}/{key}")

    def upload_html(self, html: str) -> str:
        key = f"{self.config.s3_prefix}/index.html"
        try:
            self._put(key, html.encode("utf-8"), "text/html; charset=utf-8")
        except ClientError as exc:
            self.logger.error(f"HTML upload failed: {exc}")
            raise

        region = self.config.aws_region
        bucket = self.config.s3_bucket
        return f"http://{bucket}.s3-website-{region}.amazonaws.com/{key}"

    def upload_metadata(self, metadata: dict) -> None:
        key = f"{self.config.s3_prefix}/run-metadata.json"
        try:
            self._put(
                key,
                json.dumps(metadata, indent=2).encode("utf-8"),
                "application/json",
            )
        except ClientError as exc:
            self.logger.warning(f"Metadata upload failed (non-fatal): {exc}")


# ──────────────────────────────────────────────────────────────
#  ORCHESTRATOR
# ──────────────────────────────────────────────────────────────

class DocGenerator:
    """
    Runs the full pipeline:
      1. Scan repository
      2. Chunk each module
      3. Call LLM per chunk  → per-module HTML sections
      4. Synthesize final HTML page
      5. Upload to S3
    """

    def __init__(self, config: Config):
        self.config   = config
        self.scanner  = FileScanner(config)
        self.chunker  = Chunker(config)
        self.llm      = LLMClient(config)
        self.uploader = S3Uploader(config)
        self.logger   = setup_logger("DocGenerator")

    # ──────────────────────────────────────────────────────────
    def run(self) -> str:
        start_time   = time.time()
        generated_at = datetime.now().strftime("%B %d, %Y at %H:%M UTC")

        self._banner("Smart Documentation Generator — Pipeline Start")
        self.logger.info(f"LLM mode   : {self.config.llm_mode.upper()}")
        self.logger.info(f"Project    : {self.config.project_name}")
        self.logger.info(f"Repo path  : {self.config.repo_path}")
        self.logger.info(f"S3 bucket  : {self.config.s3_bucket}")

        # ── Step 1: Scan ──────────────────────────────────────
        self.logger.info("STEP 1/4 │ Scanning repository...")
        modules = self.scanner.scan()

        if not modules:
            self.logger.error("No eligible files found. Aborting.")
            sys.exit(1)

        # ── Step 2: Generate per-module docs ──────────────────
        self.logger.info(
            f"STEP 2/4 │ Generating docs for {len(modules)} modules..."
        )
        module_sections: dict = {}

        for idx, module in enumerate(modules, 1):
            self.logger.info(
                f"  [{idx:>2}/{len(modules)}] "
                f"{module.name:<30} ({module.file_count} files)"
            )

            chunks = self.chunker.chunk_module(module)
            if not chunks:
                self.logger.warning("           No readable content — skipping")
                continue

            section_parts = []

            for chunk_idx, chunk in enumerate(chunks, 1):
                self.logger.info(
                    f"           Chunk {chunk_idx}/{len(chunks)} "
                    f"→ {self.config.llm_mode.upper()} call..."
                )
                try:
                    part = self.llm.generate_module_docs(
                        module_name  = module.name,
                        chunk        = chunk,
                        chunk_index  = chunk_idx,
                        total_chunks = len(chunks),
                    )
                    section_parts.append(part)
                except Exception as exc:
                    self.logger.error(f"           Chunk {chunk_idx} failed: {exc}")
                    section_parts.append(
                        "<p class='error'>"
                        "Documentation unavailable for this section."
                        "</p>"
                    )

            module_sections[module.name] = (
                f'\n<section id="{module.name}" class="module-section">\n'
                f'  <h2 class="module-title">{module.display_name}</h2>\n'
                + "\n".join(section_parts)
                + "\n</section>\n"
            )

        # ── Step 3: Synthesize ────────────────────────────────
        self.logger.info("STEP 3/4 │ Synthesizing final HTML document...")
        try:
            final_html = self.llm.synthesize_final_html(
                project_name        = self.config.project_name,
                project_description = self.config.project_description,
                module_entries      = module_sections,
                generated_at        = generated_at,
            )
        except Exception as exc:
            self.logger.warning(
                f"Synthesis call failed ({exc}) — using fallback layout"
            )
            final_html = self._fallback_html(module_sections, generated_at)

        # ── Step 4: Upload ────────────────────────────────────
        self.logger.info("STEP 4/4 │ Uploading to S3...")
        public_url = self.uploader.upload_html(final_html)

        elapsed  = round(time.time() - start_time, 1)
        metadata = {
            "project"           : self.config.project_name,
            "llm_mode"          : self.config.llm_mode,
            "generated_at"      : datetime.now().isoformat(),
            "modules_documented": len(module_sections),
            "api_calls_made"    : self.llm.calls_made,
            "input_tokens"      : self.llm.total_input_tokens,
            "output_tokens"     : self.llm.total_output_tokens,
            "total_tokens"      : self.llm.total_tokens,
            "elapsed_seconds"   : elapsed,
            "public_url"        : public_url,
        }
        self.uploader.upload_metadata(metadata)

        self._banner("Pipeline Complete")
        self.logger.info(f"  LLM mode           : {self.config.llm_mode.upper()}")
        self.logger.info(f"  Modules documented : {len(module_sections)}")
        self.logger.info(f"  LLM calls made     : {self.llm.calls_made}")
        if self.config.llm_mode == "claude":
            self.logger.info(
                f"  Total tokens used  : {self.llm.total_tokens:,}"
            )
        self.logger.info(f"  Elapsed time       : {elapsed}s")
        self.logger.info(f"  Public URL         : {public_url}")

        return public_url

    # ──────────────────────────────────────────────────────────
    def _banner(self, text: str) -> None:
        width = 60
        self.logger.info("─" * width)
        self.logger.info(f"  {text}")
        self.logger.info("─" * width)

    # ──────────────────────────────────────────────────────────
    def _fallback_html(self, module_sections: dict, generated_at: str) -> str:
        """Minimal valid HTML — used when the synthesis LLM call fails."""
        sections = "\n".join(module_sections.values())
        return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{self.config.project_name} — Documentation</title>
  <style>
    *, *::before, *::after {{ box-sizing: border-box; }}
    body {{
      font-family: system-ui, -apple-system, sans-serif;
      max-width: 1100px; margin: 0 auto; padding: 2rem;
      color: #1e293b; line-height: 1.6;
    }}
    h1 {{ font-size: 2rem; color: #0f172a; }}
    h2.module-title {{
      font-size: 1.4rem; color: #1e3a5f;
      border-bottom: 2px solid #3b82f6; padding-bottom: .4rem;
    }}
    .module-section {{ margin-top: 3rem; }}
    table {{ width: 100%; border-collapse: collapse; margin: 1rem 0; }}
    th {{ background: #1e293b; color: #fff;
          padding: .5rem .75rem; text-align: left; }}
    td {{ padding: .5rem .75rem; border-bottom: 1px solid #e2e8f0; }}
    tr:nth-child(even) td {{ background: #f8fafc; }}
    code {{
      background: #f1f5f9; padding: .1rem .35rem; border-radius: 3px;
      font-family: 'SFMono-Regular', Consolas, monospace; font-size: .875rem;
    }}
    .highlight-box {{
      border-left: 4px solid #3b82f6; background: #eff6ff;
      padding: .75rem 1rem; margin: 1rem 0; border-radius: 0 4px 4px 0;
    }}
    footer {{
      margin-top: 4rem; padding-top: 1rem;
      border-top: 1px solid #e2e8f0;
      color: #64748b; font-size: .85rem;
    }}
    .error {{ color: #dc2626; }}
  </style>
</head>
<body>
  <h1>{self.config.project_name}</h1>
  <p>{self.config.project_description}</p>
  <p><em>Generated: {generated_at}</em></p>
  {sections}
  <footer>
    Generated by Smart Doc Generator &middot; {generated_at}
  </footer>
</body>
</html>"""


# ──────────────────────────────────────────────────────────────
#  ENTRY POINT
# ──────────────────────────────────────────────────────────────

def main() -> None:
    config = Config()

    try:
        config.validate()
    except ValueError as exc:
        log.error(str(exc))
        sys.exit(1)

    try:
        url = DocGenerator(config).run()
        print(f"\n  Documentation live at: {url}\n")
    except KeyboardInterrupt:
        log.warning("Interrupted by user.")
        sys.exit(130)
    except Exception as exc:
        log.error(f"Fatal pipeline error: {exc}", exc_info=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
