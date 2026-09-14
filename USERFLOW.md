# Returning learner flow

An authenticated learner sees durable recent concepts and review suggestions on
the discovery screen. Starting a journey stores its owner on the active Redis
state and on the durable PostgreSQL session. Course and drill-down generations
update concept exposure and mastery signals after the response is available.

The endpoints `/api/v1/learning/summary`, `/api/v1/learning/history`, and
`/api/v1/learning/recommendations` are user-scoped from the server-side session
cookie. Guests retain the existing temporary Redis-only journey.
# Think Tree AI — User Flow

## Overview

Think Tree AI is an interactive AI teaching assistant. You give it any topic, it asks smart questions, assesses your level, and generates a complete structured course tailored to you.

---

## Step-by-Step User Journey

### Step 1: Enter a Topic

The app greets you and asks what you want to learn.

```
╔══════════════════════════════════════════════╗
║         Welcome to Think Tree AI             ║
║    Your personal AI teaching assistant.       ║
╚══════════════════════════════════════════════╝

What topic would you like to learn?
> transformers
```

You can type anything — "transformers", "quantum computing", "system design", "how databases work", etc.

---

### Step 2: Clarification Questions

The AI does NOT blindly generate a course. It asks 2-3 short clarifying questions to understand exactly what you need.

```
┌─ Clarifying Questions ──────────────────────────────┐
│ Great! A few quick questions:                       │
│ 1. Are you referring to NLP Transformers            │
│    (like GPT/BERT) or Electrical Transformers?      │
│ 2. What's your goal — academic study, job prep,     │
│    or personal curiosity?                           │
│ 3. Any specific framework (PyTorch, TensorFlow)?    │
│                                                     │
│ Please answer these briefly so I can build the      │
│ perfect course for you.                             │
└─────────────────────────────────────────────────────┘

Your answers:
> NLP transformers, I want to build them for a job, PyTorch
```

---

### Step 3: Select Your Level

You pick one of three expertise levels:

```
What is your current expertise level?
  [1] Beginner      — I know nothing, start from zero
  [2] Intermediate  — I have the basics, want to go pro
  [3] Pro           — I am an expert, give me PhD-level depth

Select your level: > 1
```

The AI confirms your level with a short acknowledgment:

```
┌─ Assessment ────────────────────────────────────────┐
│ Level: BEGINNER                                     │
│ Got it! I'll build your course from absolute zero   │
│ with simple explanations and step-by-step progress. │
└─────────────────────────────────────────────────────┘
```

#### What Each Level Means for You

| Level | What You Get |
|-------|-------------|
| **Beginner** | Starts from absolute zero. Simple language, analogies, real-world examples. Every concept explained like it's your first time hearing it. Builds up incrementally. |
| **Intermediate** | Skips the basics you already know. Focuses on advanced patterns, best practices, real-world architecture, and getting you job-ready. |
| **Pro** | PhD-level depth. Mathematical proofs, research papers, implementation from scratch, cutting-edge techniques, open problems in the field. |

---

### Step 4: Your Course is Generated

The AI generates a full structured course with modules, subtopics, projects, and resources — all tailored to your level.

```
┌─ Your Course Structure ─────────────────────────────┐
│                                                     │
│ COURSE: NLP Transformers — From Zero to Hero        │
│                                                     │
│ OVERVIEW:                                           │
│ A complete beginner-friendly course covering...     │
│                                                     │
│ PREREQUISITES:                                      │
│ - Basic Python programming                          │
│ - High school level math                            │
│                                                     │
│ MODULE 1: What is NLP?                              │
│   Duration: 2 hours                                 │
│   - What is text data and why it's special          │
│   - Tokens, words, and vocabulary                   │
│   - Why machines need numbers, not words            │
│                                                     │
│ MODULE 2: Neural Network Fundamentals               │
│   Duration: 4 hours                                 │
│   - What is a neuron (with real-world analogy)      │
│   - Layers, weights, and biases                     │
│   - Forward pass and backpropagation                │
│                                                     │
│ MODULE 3: The Attention Mechanism                   │
│   Duration: 3 hours                                 │
│   - Why older models struggled with long text       │
│   - Query, Key, Value — the restaurant analogy      │
│   - Self-attention step by step                     │
│                                                     │
│ MODULE 4: The Transformer Architecture              │
│   Duration: 5 hours                                 │
│   - Encoder and Decoder explained                   │
│   - Multi-head attention                            │
│   - Positional encoding                             │
│                                                     │
│ ... (more modules)                                  │
│                                                     │
│ HANDS-ON PROJECTS:                                  │
│ - Build a sentiment classifier from scratch         │
│ - Fine-tune a small transformer on custom data      │
│                                                     │
│ RECOMMENDED RESOURCES:                              │
│ - "Attention Is All You Need" paper                 │
│ - Jay Alammar's Illustrated Transformer             │
└─────────────────────────────────────────────────────┘
```

---

### Step 5: Drill Down or Continue

After seeing the course, you choose what to do next:

```
What would you like to do next?
  [1] Drill down into a specific module/section
  [2] Start a new topic
  [3] Exit

Your choice: > 1

Which module/section do you want to expand?
> Module 3: The Attention Mechanism
```

The AI generates detailed learning content for that specific module:

```
┌─ Deep Dive: The Attention Mechanism ────────────────┐
│                                                     │
│ ## What is Attention?                               │
│                                                     │
│ Imagine you're at a noisy party. Someone says your  │
│ name across the room — suddenly your brain "attends"│
│ to that sound and filters out everything else...    │
│                                                     │
│ ## Step-by-Step Walkthrough                         │
│ ...                                                 │
│                                                     │
│ ## Try It Yourself                                  │
│ Exercise 1: Compute attention weights by hand...    │
│                                                     │
└─────────────────────────────────────────────────────┘
```

You can keep drilling into more sections, start a completely new topic, or exit.

---

## Flow Diagram

```
 YOU                              THINK TREE AI
  │                                     │
  │  "I want to learn transformers"     │
  │ ──────────────────────────────────► │
  │                                     │
  │     "Which kind? What's your goal?" │
  │ ◄────────────────────────────────── │
  │                                     │
  │  "NLP, for a job, PyTorch"          │
  │ ──────────────────────────────────► │
  │                                     │
  │     "Pick your level: 1/2/3"        │
  │ ◄────────────────────────────────── │
  │                                     │
  │  "1 — Beginner"                     │
  │ ──────────────────────────────────► │
  │                                     │
  │     [Full structured course]        │
  │ ◄────────────────────────────────── │
  │                                     │
  │  "Drill into Module 3"             │
  │ ──────────────────────────────────► │
  │                                     │
  │     [Detailed content for Module 3] │
  │ ◄────────────────────────────────── │
  │                                     │
  │  "Exit"                             │
  │ ──────────────────────────────────► │
  │                                     │
  │     "Happy learning!"              │
  │ ◄────────────────────────────────── │
```

---

## Key User Experience Principles

1. **No assumptions** — The AI always asks before generating, never guesses wrong
2. **Level-appropriate** — Content depth matches exactly what you need
3. **Non-linear exploration** — Drill into any section, in any order, as many times as you want
4. **Continuous loop** — Switch topics without restarting the app
5. **Clean output** — Rich-formatted panels, no raw text dumps
