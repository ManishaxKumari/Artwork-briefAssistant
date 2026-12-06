# Briefora - https://briefora.streamlit.app/

### From a messy change-request email to a brief the design agency can't misread

[![tests](https://github.com/ManishaxKumari/Artwork-briefAssistant/actions/workflows/tests.yml/badge.svg)](https://github.com/ManishaxKumari/Artwork-briefAssistant/actions/workflows/tests.yml)

Built for **Esko AIForge — Problem 1: Artwork Change Request to Revision Brief**
(Dancing Fish Granola Co., Berry Crunch 480 g).

> **Demo video (under 2 min):** _add your link here_
> **Code:** https://github.com/ManishaxKumari/Artwork-briefAssistant

---

## The problem, in one story

Picture the brand manager for Berry Crunch granola. An email lands:

> *"We are moving Berry Crunch from 480 g to 600 g… the oil is now sunflower oil
> only, and we are replacing the honey with date syrup. Please remove the line
> 'Start tapping, swishing & shaking your tail fins!'… The new barcode is coming
> from the GS1 team next week, so leave that empty for now."*

It reads like four or five changes. But on the actual pack, that email touches
**sixteen things**:

- **The weight:** the net weight, the ounce figure next to it, the servings
  count and the per-pack nutrition column.
- **Removing honey:** the ingredient list, the "MADE WITH REAL HONEY" claim, the
  honey-drop illustration and the product description.
- **The barcode:** it has to be left empty, but how empty? The box, the digits,
  or both?

The email never mentions most of these. If the brief to the agency just says
*"change the weight to 600 g"*, the agency guesses, the proof comes back wrong,
and everyone loses a week to rework. A wrong allergen or weight on a printed
pack can even mean a recall.

**Briefora reads the email and the artwork together, works out everything on
the pack that has to change, asks you when it isn't sure, and hands the agency a
brief with one row per change, each with its proof.**

---

## What it feels like to use

1. **Drop in the pack artwork** (PDF or image).
2. **Paste the email** from the product team.
3. *(Optional)* **Add the product spec sheet** (Excel/CSV) for extra context.
4. Press **Create the brief**. About a minute later you see:
   - **01 What the email asks for:** a short table of each change, next to the
     exact line of the email it came from.
   - **02 A few questions first:** only the questions that block a correct
     brief, one at a time, with suggested answers.
   - **03 The brief, row by row:** one card per change. **Sign off**, **edit**
     or **drop** each one. **Show on artwork** draws a box around the element
     on the pack.
   - **04 Sign it off:** export the brief as **PDF, Word, CSV and JSON**.
5. Weeks later, when the agency sends back the revised artwork, upload it under
   **Check what the agency sent back**. Briefora tells you, row by row, what was
   done, what was missed, and what was changed that nobody asked for.

No settings, no jargon, no prompt writing. If something goes wrong, you get one
plain sentence, not a stack trace.

---

## How we cover the eight things the problem asks for

| # | The problem asks… | What Briefora does |
|---|---|---|
| 1 | Extract every requested change from the email | Splits the email into separate changes, each tied to the **exact sentence** it came from. If that sentence can't be found word for word in the email, the change is flagged. |
| 2 | Locate each affected element on the artwork | Reads the pack **twice**: once to list everything printed, then again to search for every place each change shows up. It records the page, panel and position, so **Show on artwork** can draw a box. |
| 3 | Find changes the email didn't mention | Uses a packaging checklist (*weight → ounces, servings, per-pack nutrition, barcode; ingredient → claims, imagery, allergens…*) to find knock-on changes, **but only where that element is actually printed on this pack**. |
| 4 | Detect conflicts between email and artwork | Quotes both sides: *"the email says X, the pack prints Y. Which is right?"* It also catches the pack disagreeing with itself. |
| 5 | Ask follow-up questions for missing info | Asks only what blocks a correct row (new nutrition values, new ingredient order…), merges duplicates, and offers suggested answers. Your answer becomes that row's source. |
| 6 | Brief as a table with the 6 fixed columns | `Element · Current value on artwork · New value · Location on artwork · Reason for change · Source`: exactly these, in this order. |
| 7 | List what the designer must NOT change | A separate **"Leave these alone"** list: logo, mascot, brand colours, every claim the change doesn't touch. |
| 8 | Let the user accept, edit or reject each row | Nothing goes to the agency until **every row has a human decision**. Dropped rows are kept in a log, not deleted. |

---

## ✨ What makes Briefora different

### 1. The AI suggests, the code double-checks
Most AI tools write an answer and hope it's right. In Briefora, the AI only
**proposes**. Plain code then checks every proposal before it can reach the
brief, and the code can only **remove or correct** what the AI said, never
add to it:

- A change is only accepted if its quote really appears in the email.
- A current value is only accepted if it's really printed on the pack.
- A row for something that isn't on the pack is **dropped** and turned into a
  question.
- A row with no source is dropped.

So even a confident AI mistake can't slip into the brief unchecked.

### 2. It finds what the email *forgot*, and proves it
On the sample pack, **6 rows** come from the email and **10 more** come from
things the email never said: the ounce figure, the servings line, the per-pack
nutrition column, the honey claim, the honey illustration… Each one says
*"Implied by change 3"* so you can see the reasoning.

### 3. It refuses to make up numbers
Converting 600 g to 21.2 oz is arithmetic, so Briefora does it. New nutrition
values, sugar content or ingredient order are not arithmetic, so Briefora
**asks** and writes *"to be supplied by product team"* until someone answers.
Removing honey doesn't make a product vegan either; that's a certification
decision, so it asks instead of changing the logo.

### 4. A missing value isn't the same as a question
The barcode is coming from GS1 next week, and nobody here can answer that. So
instead of asking, Briefora writes the exact instruction ("leave the barcode
area empty, new code to follow from GS1 team") and lists GS1 as the owner of
that open item.

### 5. It honestly tells you how sure it is
Every brief opens with one line about its own confidence:

```
Evidence: 16 rows: 6 explicit from the email, 10 implied by those changes.
15 verified against text read from the artwork, 1 needs visual verification.
```

That one unverified row (an illustration, which has no text to match) is
flagged, so the agency knows exactly what to check by eye.

### 6. It checks the pack's own maths, with no AI involved
Before anything changes, Briefora checks that the printed pack adds up:
barcode check digits, ingredient percentages, grams vs ounces vs servings,
nutrition columns, and allergen emphasis. On the agency's revision, this caught
a per-pack nutrition column relabelled **600 g** but still showing the **480 g**
figures, a mistake a human reviewer easily misses.

### 7. It closes the loop: checking the agency's work
Most tools stop at the brief. Briefora also checks the revised artwork
against the brief. It shows **Done / Missed / Partly done / Changed without
being asked**, points to where the old text is still printed, and compares
round 2 against round 1. This uses plain text matching, so it costs nothing,
gives the same answer every time, and needs no API key.

### 8. Hard to trick, and not tied to one product
- An email with hidden instructions ("ignore your rules and…") produces
  **exactly the same brief** as the clean email. A test proves it.
- Nothing is hard-coded to Berry Crunch: a test runs a shampoo bottle through
  the whole pipeline and fails if any granola word leaks into its brief.

---

## Architecture

```mermaid
flowchart TB
    U(["👤 Brand manager"])

    APP["🖥️ <b>Web app</b><br/>upload · answer questions · sign off rows · export<br/><i>Streamlit · HTML/CSS theme</i>"]

    subgraph ENGINE["⚙️ Brief engine · Python 3.11+ · Pydantic models"]
        direction LR
        RD["📥 Readers<br/>text · positions · page images<br/><i>PyMuPDF · Pillow · openpyxl</i>"]
        S1["1 · Email<br/>→ changes"]
        S2["2 · Read<br/>the pack<br/><i>vision</i>"]
        S3["3 · Knock-on<br/>changes"]
        S4["4 · Conflicts &<br/>questions"]
        BB["📋 Brief builder<br/>6 columns · do-not-change<br/>open items · evidence<br/><i>pandas</i>"]
        RD --> S1 --> S2 --> S3 --> S4 --> BB
    end

    subgraph AI["🤖 AI gateway"]
        direction LR
        CL["Claude Sonnet 5.5<br/>default<br/><i>anthropic SDK · tool calls</i>"]
        GE["Gemini 3.5 Flash-Lite<br/>free option<br/><i>google-genai SDK · JSON schema</i>"]
    end

    subgraph RULES["✔ Rule-based checks · no AI"]
        direction LR
        PC["Pack maths<br/>barcode · % · oz · nutrition<br/><i>plain Python rules</i>"]
        VR["Revision check<br/>agency proof vs brief<br/><i>text diff · NumPy pixel diff</i>"]
    end

    KB[("📚 Packaging checklist<br/>+ allergen list<br/><i>Markdown files</i>")]
    OUT[["📄 PDF · Word · CSV · JSON<br/><i>ReportLab · python-docx</i>"]]
    TEST[["🧪 573 tests<br/><i>pytest · Streamlit AppTest<br/>GitHub Actions CI</i>"]]

    U <--> APP
    APP <--> ENGINE
    KB -.->|"rules"| ENGINE
    ENGINE <-->|"strict schema<br/>+ code checks"| AI
    ENGINE --> RULES
    ENGINE --> OUT
    TEST -.->|"replays recorded<br/>AI answers"| AI

    classDef ai fill:#5b3fd6,stroke:#3b2a8f,color:#fff;
    classDef rule fill:#d4ff3a,stroke:#7a9400,color:#1c2400;
    classDef plain fill:#ffffff,stroke:#888,color:#111;
    class S1,S2,S3,S4,CL,GE ai;
    class PC,VR rule;
    class RD,BB,KB,OUT,APP,TEST plain;
```

*The line in italics on each box names the technology it runs on. **Purple** = AI, **green** = plain-code checks, **white** = inputs, data and outputs.*

| Layer | What it does | Why it's built this way |
|---|---|---|
| **Web app** | The only thing the user sees: upload, answer, sign off, export, check the proof | Plain words and buttons, no settings. Non-technical users never touch code or prompts. |
| **Brief engine** | Runs the readers and the four AI stages in order and passes each one's checked result to the next | Small steps are easy to check. One giant prompt can't be checked. |
| **Readers** | Pull the real text, its position and page images out of the artwork, plus the optional spec sheet | Gives the code something to **check the AI against**, and lets the app draw boxes on the pack. |
| **AI stages** | Extract changes, read the pack, find knock-on changes, raise questions | Each is followed by code that can only remove or correct what the AI said, never add to it. |
| **Rule-based checks** | Check the pack's maths, and later check the agency's revision | No AI, so they're free, instant and give the same answer every time. |
| **Knowledge files** | The packaging checklist and allergen list, as plain Markdown | Teach Briefora a new rule by editing a text file, with no code change. |
| **AI gateway** | The single door every AI call goes through | Swap Claude ↔ Gemini with one line in `.env`. Tests replay recorded answers, so all 573 run with no key and no internet. |
| **Brief builder** | Assembles the 6-column brief, the do-not-change list and open items, then exports | One source of truth for the screen and every export format. |

---

## How it works, step by step

```mermaid
flowchart LR
    A["📧 Email<br/>(pasted)"] --> P1
    B["🖼️ Pack artwork<br/>(PDF / image)"] --> P0
    S["📊 Spec sheet<br/>(optional Excel)"] -.-> P3

    P0["Read the file<br/>text + positions"] --> P2
    P1["🤖 Pull out<br/>the changes"] --> G1{{"✔ quote really<br/>in the email?"}}
    G1 --> P2["🤖 Read the pack<br/>(two passes)"]
    P2 --> G2{{"✔ value really<br/>printed on pack?"}}
    G2 --> P3["🤖 Work out<br/>knock-on changes"]
    P3 --> G3{{"✔ element exists?<br/>✔ has a source?"}}
    G3 --> P4["🤖 Find conflicts<br/>& missing info"]
    P4 --> Q["🙋 You answer<br/>questions"]
    Q --> R["🙋 You sign off,<br/>edit or drop rows"]
    R --> X["📄 Brief<br/>PDF · Word · CSV · JSON"]
    X -.->|"agency sends<br/>revision back"| V["✔ Revision check<br/>(no AI)"]

    classDef ai fill:#5b3fd6,stroke:#3b2a8f,color:#fff;
    classDef gate fill:#d4ff3a,stroke:#7a9400,color:#1c2400;
    classDef human fill:#fff,stroke:#888,color:#111;
    class P1,P2,P3,P4 ai;
    class G1,G2,G3,V gate;
    class Q,R,X human;
```

**Purple** steps use the AI. **Green** steps are plain code that checks the
AI's work. **White** steps are you.

The pipeline in plain words:

| Step | What happens | AI? |
|---|---|---|
| 0. Read the file | Turn each page into an image, pull out every word with its position | No |
| 1. Email → changes | List each requested change with its exact quote, then check every quote really appears in the email | AI, then a check |
| 2. Read the pack | Pass 1 lists everything printed. Pass 2 searches for every place a change shows up. Each value is matched against the file's own text. | AI (vision), then a check |
| 3. Knock-on changes | Apply the packaging checklist, drop anything not on the pack, convert units, build the "leave alone" list | AI, then checks |
| 4. Conflicts and gaps | Find what doesn't add up or is missing, merge duplicate questions | AI + rules |
| 5. Questions | Your answers fill in rows. An answer that contradicts the email is flagged, not quietly applied. | You |
| 6. Review and export | Every row gets your decision, then export | You |
| 7. Revision check | Compare the agency's revision with the brief | No |

Every AI call goes through **one single function** (`src/llm.py`). That's why
we can swap AI providers without touching anything else, and why all 573
tests run with no API key and no internet.

---

## AI models and tech stack, and why we chose them

| Piece | What we use | Why |
|---|---|---|
| **AI model (default)** | **Claude Sonnet 5.5** (Anthropic) | Strong at reading packaging images and following strict rules. Its *forced tool calls* make it return data in our exact format, not free text. |
| **AI model (free option)** | **Gemini 3.5 Flash-Lite** (Google) | Has a real free tier (no card), reads images, and supports strict JSON output. Lets anyone run the project at no cost. Switch with one line in `.env`. |
| **Structured output** | Pydantic schemas + forced tool calls / JSON schema | The AI must fill in a form, not write an essay. Output that doesn't match the form is rejected outright, never half-used. Network hiccups are retried automatically. |
| **Reading artwork** | PyMuPDF | Gets the real text and its exact position from the PDF. This is what lets us *prove* values and draw boxes on the pack. |
| **Spec sheets** | openpyxl | Reads the brand's Excel content sheet as extra evidence. |
| **App** | Streamlit | A clean web app in pure Python, so non-technical users get buttons and cards, not a terminal. |
| **Exports** | ReportLab (PDF), python-docx (Word), CSV, JSON | The agency gets the format it works in. |
| **Image comparison** | Pillow + NumPy | Spots where pictures changed between the original and the revision. |
| **Testing** | pytest + Streamlit AppTest, GitHub Actions | 573 tests on Python 3.11–3.13, using recorded AI replies, so they're free and repeatable. |

**Why not just one big prompt?** Because one big prompt can't be checked. We
split the work into small steps, so each AI answer is small and each one is
checked by code before the next step uses it.

---

## Try it in 5 minutes

```bash
git clone https://github.com/ManishaxKumari/Artwork-briefAssistant.git
cd Artwork-briefAssistant

python -m venv .venv
.venv\Scripts\activate            # Mac/Linux: source .venv/bin/activate
pip install -r requirements.txt
```

Add an AI key. The free option needs no card. Create a file called `.env`:

```
LLM_PROVIDER=gemini
GEMINI_API_KEY=your-key-from-aistudio.google.com
```

(Or `LLM_PROVIDER=anthropic` with `ANTHROPIC_API_KEY=...` for Claude.)

Start the app:

```bash
streamlit run app.py
```

Use the sample files: drop in `samples/example_artwork.pdf` and paste the text
of `samples/email.txt`.

> **No key at all?** You can still see the full result:
> `python -m tools.make_sample_output` rebuilds the complete sample brief from
> recorded AI replies into `samples/sample_output/`. Run
> `python -m src.config` if anything about the setup looks wrong; it explains
> what's missing in plain words.

---
## What you get: a sample brief row

```
Element                  : Front-of-pack marketing line
Current value on artwork : Start tapping, swishing & shaking your tail fins!
New value                : Berry good mornings start with a splash of crunch
Location on artwork      : Front panel, below the mascot
Reason for change        : Product team replaced the front-of-pack copy.
Source                   : Email: "remove the line "Start tapping, swishing & shaking your tail fins!""
```

The full brief is in [`samples/sample_output/`](samples/sample_output/) as PDF,
Word, CSV, JSON and plain text, along with the **Do not change** list, the
**Open items** list and the evidence for every row.

---

## Honest limits

We'd rather tell you what Briefora doesn't do than have you discover it:

- **Flat images are weaker than PDFs.** A JPG still gets a full brief, but
  nothing can be matched against real text, so every row is marked "check by
  eye", and the app says so.
- **No layout engine.** It can't tell whether new text physically fits the
  space. It flags this for the agency instead of guessing.
- **Not a legal sign-off.** It follows common packaging practice, not
  country-specific labelling law.
- **It never re-orders ingredients itself.** It has no recipe data, so it asks.
- **The real client artwork wasn't supplied**, so `samples/example_artwork.pdf`
  is a realistic stand-in we generated. Nothing is tuned to it: drop in any real
  pack and Briefora reads that instead.

---


## Project layout (for the curious)

```
app.py                     The web app
src/
  pipeline.py              Runs the steps in order
  llm.py                   The ONE place that talks to the AI
  stages/                  One file per step (email, artwork, impact, conflicts, Q&A,
                           pack checks, revision check)
  knowledge/
    dependencies.md        The packaging checklist: edit this to teach it a new rule,
                           no code needed
  brief.py                 Builds and exports the brief
  spec_sheet.py            Reads the optional Excel spec sheet
samples/                   Sample pack, email, agency revisions and finished brief
tests/                     573 tests, all run without an API key
docs/pipeline.md           Step-by-step technical details
```

Run the tests with `python -m pytest`.
