# Memory boundary

Agent nodes remain pure: they receive state, call the model, and return state.
After a course or drill-down response is generated, the API route invokes the
best-effort `LearningMemoryService`. It normalizes extracted terms, upserts
canonical concepts, records a learning event, and updates deterministic
`user_concepts` mastery. This keeps persistence outside LangGraph and leaves a
future structured extractor or semantic-memory phase replaceable.
# Think Tree AI — Agent Architecture & Flow

## Agentic Architecture Overview

Think Tree AI uses a **stateful, graph-based agentic architecture** built on **LangGraph**. The system is not a simple prompt-response chain — it is a multi-node state machine where each node performs a specific role, and conditional routing determines the next step based on the current state.

### Why Agentic?

Traditional chatbots follow a linear request-response pattern. Think Tree AI is different:

- It **decides** what to ask based on the topic
- It **assesses** the user's level using LLM reasoning
- It **routes** to different prompt strategies based on that assessment
- It **loops** to allow iterative exploration
- It **recovers** from errors by routing to END gracefully

This makes it an **agent** — a system that takes autonomous decisions within a defined workflow.

---

## System Components

### 1. State (`agents/state.py`)

The central data structure that flows through every node:

```
AgentState
├── topic                  # Raw topic from user
├── clarification_questions # LLM-generated questions
├── clarification_answers  # User's responses
├── level_input            # User's selected level (1/2/3)
├── level                  # Resolved level (beginner/intermediate/pro)
├── context                # Combined context for course generation
├── course_output          # Generated course content
├── current_step           # Routing signal for conditional edges
└── error                  # Error message (triggers END if set)
```

State is **immutable per transition** — each node returns a new state dict, never mutates in place.

### 2. Nodes (`agents/nodes.py`)

Each node is a pure function: `(AgentState) -> AgentState`

| Node | Role | Uses LLM? | User Input? |
|------|------|-----------|-------------|
| `topic_intake_node` | Collects topic from user | No | Yes |
| `clarify_topic_node` | Generates clarifying questions, collects answers | Yes | Yes |
| `assess_level_node` | Presents level options, LLM confirms assessment | Yes | Yes |
| `generate_course_node` | Generates full course structure | Yes | No |
| `present_course_node` | Formats and displays the course | No | No |
| `post_course_node` | Presents next-action menu | No | Yes |
| `drill_down_node` | Generates detailed content for a section | Yes | Yes |

### 3. Graph (`agents/graph.py`)

The LangGraph `StateGraph` defines how nodes connect:

```
                    ┌──────────────┐
            START──►│ topic_intake │
                    └──────┬───────┘
                           │
                    ┌──────▼───────┐
                    │   clarify    │ ◄── Groq API call #1
                    └──────┬───────┘
                           │
                    ┌──────▼───────┐
                    │ assess_level │ ◄── Groq API call #2
                    └──────┬───────┘
                           │
                    ┌──────▼────────────┐
                    │ generate_course   │ ◄── Groq API call #3
                    └──────┬────────────┘
                           │
                    ┌──────▼────────────┐
                    │ present_course    │
                    └──────┬────────────┘
                           │
                    ┌──────▼────────────┐
                    │   post_course     │
                    └──┬───┬────────┬───┘
                       │   │        │
              ┌────────┘   │        └────────┐
              ▼            ▼                 ▼
        ┌───────────┐ ┌──────────┐     ┌─────────┐
        │ drill_down│ │  topic   │     │   END   │
        │ (Groq #4) │ │  intake  │     │         │
        └─────┬─────┘ └──────────┘     └─────────┘
              │             ▲
              └─► post_course
```

### 4. LLM Service (`services/llm_service.py`)

- **Singleton pattern** — one instance shared across all nodes
- Wraps `ChatGroq` from `langchain-groq`
- Sends `SystemMessage` + `HumanMessage` per call
- All API errors caught and wrapped in `RuntimeError`
- Model and parameters loaded from `config.yaml`

### 5. Prompt Templates (`prompts/templates.py`)

Five prompt categories, each engineered for a specific purpose:

| Template | Purpose |
|----------|---------|
| `CLARIFICATION_SYSTEM` | Makes the LLM ask smart follow-up questions about the topic |
| `LEVEL_ASSESSMENT_SYSTEM` | Makes the LLM classify user into beginner/intermediate/pro |
| `COURSE_GENERATION["beginner"]` | Zero-knowledge course — analogies, step-by-step, fundamentals |
| `COURSE_GENERATION["intermediate"]` | Skip basics — advanced patterns, best practices, job-ready |
| `COURSE_GENERATION["pro"]` | PhD-level — math proofs, papers, from-scratch implementation |
| `DRILL_DOWN_SYSTEM` | Expands a specific module with depth matching the user's level |

---

## Routing Logic

### Conditional Edges

The graph uses two routing functions:

**`_route_on_error`** — After every LLM-calling node:
```
if state has error → END
else → next step (from current_step field)
```

**`_route_after_post_course`** — After the user picks an action:
```
if "drill_down" → drill_down node
if "new_topic"  → topic_intake node (full restart)
else            → END
```

### Error Handling Strategy

```
Node executes
  │
  ├── Success → sets current_step to next node, error = ""
  │
  └── Exception caught → sets error message, current_step unchanged
                              │
                              └── _route_on_error sees error → END
                                  main.py prints error to user
```

No unhandled exceptions reach the user. Every LLM call is wrapped in try/except.

---

## Data Flow Through the Graph

```
topic_intake:     {} → {topic: "transformers"}

clarify:          {topic} → {topic, clarification_questions, clarification_answers, context}

assess_level:     {topic, context} → {topic, context, level: "beginner"}

generate_course:  {topic, context, level} → {topic, context, level, course_output: "..."}

present_course:   {course_output} → displays to terminal, passes state through

post_course:      {} → {current_step: "drill_down" | "new_topic" | "exit"}

drill_down:       {topic, level, context: "Module 3"} → {course_output: "detailed content..."}
```

---

## Agent Types & Responsibilities

This system has **one orchestrator agent** with **specialized node behaviors**, not multiple independent agents. The specialization happens at the prompt level:

| Behavior | How It's Achieved |
|----------|------------------|
| **Interviewer** | `clarify_topic_node` + `CLARIFICATION_SYSTEM` prompt |
| **Assessor** | `assess_level_node` + `LEVEL_ASSESSMENT_SYSTEM` prompt |
| **Course Designer** | `generate_course_node` + level-specific `COURSE_GENERATION` prompt |
| **Deep Dive Tutor** | `drill_down_node` + `DRILL_DOWN_SYSTEM` prompt |
| **Router** | LangGraph conditional edges handle all flow control |

The single LLM (Groq) plays different roles depending on which system prompt it receives. This is more efficient than running multiple models and avoids the complexity of inter-agent communication.

---

## Technology Stack

| Component | Technology | Why |
|-----------|-----------|-----|
| Agent Orchestration | LangGraph | Stateful graph with conditional routing, human-in-the-loop |
| LLM Provider | Groq API | Fast inference, OpenAI-compatible |
| LLM Model | `openai/gpt-oss-120b` | Largest available model on Groq |
| LLM Integration | `langchain-groq` | Native LangChain integration |
| Data Validation | Pydantic | Type-safe schemas |
| Configuration | YAML | Clean, readable config |
| Terminal UI | Rich | Panels, markdown rendering, colored prompts |
| Environment | python-dotenv | Secure API key management |

---

## Production Qualities

- **Singleton LLM service** — no redundant connections
- **YAML configuration** — change model/params without touching code
- **Structured logging** — every LLM call and error logged with timestamps
- **Graceful error handling** — try/except on every external call, errors route to END
- **Clean state management** — immutable state transitions, no side effects
- **No regex** — all parsing uses simple string operations
- **Keyboard interrupt handling** — Ctrl+C exits cleanly
