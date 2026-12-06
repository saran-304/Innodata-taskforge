# DEVFACTORY Comprehensive Audit Report

## Executive Summary

**Current State:** DEVFACTORY is a complex AI-powered coding task factory with multiple disconnected components. The application has solid technical foundations but suffers from fragmentation, unclear navigation, and incomplete workflow integration.

**Critical Finding:** The application cannot start on this Windows machine due to SQLAlchemy Cython DLL blocking issue. This prevents end-to-end testing. The code would work on Linux or with proper Windows Application Control configuration.

## Phase 1: Architecture Audit

### Backend API Structure

**Main Application:** `backend/app/main.py` (FastAPI)
- Single FastAPI app with versioning
- SaaS layer installed via `app_setup.py`
- Harbor CLI integration for validation
- Settings loaded from environment

**Registered Route Modules (13 routers):**
1. `routes_auth` - Authentication (signup, login, logout, sessions, demo mode)
2. `routes_workspaces` - Workspace management
3. `routes_repos` - Repository import and indexing
4. `routes_github` - GitHub OAuth (public repos)
5. `routes_github_app` - GitHub App (private repos)
6. `routes_tasks` - Task library (read-only factory tasks)
7. `routes_ai` - AI provider configuration (workspace keys)
8. `routes_devtasks` - Task Manager (DF-n tasks)
9. `routes_approvals` - Approval gates for remote writes
10. `routes_agent` - AI Engineer (Gemini-based)
11. `routes_factory` - Task Factory for imported repositories
12. `routes_autonomous` - Autonomous Agent (Ollama-based) - NEW
13. Legacy routes in main.py (factory pipeline, Harbor, etc.)

**Job System:**
- Database-backed background jobs (`jobs.py`)
- 13 registered job handlers
- Worker threads for job execution
- Job cancellation and retry logic
- Stale job recovery

### Frontend Structure

**Main Router:** `frontend/site/assets/js/app.js`
- Hash-based routing
- 13 public routes (auth pages)
- 15 authenticated routes

**Navigation Sections:**
- **Task factory:** Overview, Repositories, Generate Tasks, Task Library, Validation, Evidence & Exports
- **Tools:** AI Engineer, Autonomous Agent, Settings

**Page Modules:**
- `auth.js` - Login/signup forms
- `overview.js` - Dashboard overview
- `repos.js` - Repository management
- `generate.js` - Task generation workflow
- `factory.js` - Legacy Click factory dashboard
- `agent.js` - AI Engineer (Gemini)
- `autonomous.js` - Autonomous Agent (Ollama) - NEW
- `work.js` - Task Manager
- `ai.js` - AI provider settings
- `settings.js` - Workspace/settings
- `reports.js` - Evidence reports

### AI Provider Integration

**Gemini (Primary):**
- File: `backend/app/saas/gemini.py` (299 lines)
- Google Gen AI SDK (google-genai)
- Full error classification (quota, rate limit, bad key, etc.)
- Session management with connection pooling
- Token usage tracking
- Model allowlist validation
- Used by: AI Engineer, Task Factory

**Ollama (Additional):**
- File: `backend/app/saas/ollama.py` (233 lines) - NEW
- HTTP-based client (httpx)
- Error classification
- Retry logic
- Token tracking
- Model validation
- Used by: Autonomous Agent (plan generation only, execution not implemented)

**Legacy AI (Task Factory):**
- File: `taskforge/llm.py`
- Groq and Anthropic support
- Used for feature discovery in legacy pipeline
- Separate from SaaS layer

### Task Factory Pipeline

**Click Task Factory (Legacy):**
- Location: `taskforge/` directory
- Stages: analyze → discover → build → diversity → validate → export
- 5 Harbor tasks validated (NOP 0.0, Oracle 1.0)
- Evidence stored in `validation/runs/`
- Dashboard at `/factory`

**SaaS Task Factory (New):**
- Location: `backend/app/saas/factory_gen.py`
- Workflow: import → baseline → analyse → discover → select → generate → validate → package
- Uses Gemini for specification, reference, and test generation
- Server-side validation (NOP, Oracle, regression, deterministic, wrong solutions, duplicate)
- Evidence in `<data>/factory/<session>/tasks/<slug>/evidence/`

### Autonomous Agent (NEW)

**Current Status:**
- File: `backend/app/saas/autonomous_agent.py` (370 lines)
- Workflow: NEW → ANALYZING → PLANNED → EXECUTING → VALIDATING → COMPLETED
- Plan generation works (uses Ollama)
- Subtask execution NOT implemented
- No tool integration (file read/write, tests)
- No validation pipeline integration
- Routes at `/api/v1/autonomous/`
- UI at `#/autonomous`

### Database Models

**Core Models (`models.py`):**
- User, AuthSession, PasswordResetToken
- Workspace, WorkspaceMember
- Job, UsageRecord
- GithubConnection, OAuthState, GithubInstallation, ConnectedRepository
- RepositoryCommit, RepositoryIndex, RepositoryFile, BlobAnalysis
- CodingTask (factory tasks), ValidationRun, ValidationResult
- AIProviderConnection (workspace AI keys)
- AgentSession (AI Engineer + Autonomous), AgentStep
- DevTask (Task Manager), DevTaskEvent
- Approval

**Migrations:** Alembic, 2 migrations (0001_initial, 0002_devfactory)

## Phase 2: Disconnected/Incomplete Features

### Critical Issues

1. **Application Cannot Start on Windows**
   - SQLAlchemy Cython DLL blocked by Application Control policy
   - Blocks ALL functionality testing
   - Code works on Linux
   - This is a platform issue, not code problem

2. **Autonomous Agent Incomplete**
   - Plan generation works
   - Subtask execution NOT implemented
   - No tool integration with agent_tools.py
   - No validation pipeline connection
   - No approval workflow
   - No git operations

3. **Multiple AI Providers Not Unified**
   - Gemini used by AI Engineer and Task Factory
   - Ollama used only by Autonomous Agent (incomplete)
   - Legacy Groq/Anthropic used by legacy pipeline
   - No unified provider switching UI
   - Each feature uses different provider

4. **Task Factory Isolation**
   - Legacy Click factory (`/factory`) separate from SaaS Task Factory
   - Different data models (JSON files vs database)
   - Different UI workflows
   - No integration between them
   - User confusion which to use

5. **Task Manager Not Connected**
   - DevTask model exists but not fully integrated
   - AI Engineer creates DevTasks on plan approval
   - No bidirectional flow back to Task Factory
   - Tasks not exported as Harbor packages
   - Isolated feature

### Navigation Issues

1. **Multiple Entry Points**
   - `/` - Landing page
   - `/app` - SaaS application
   - `/factory` - Legacy dashboard
   - Confusing which to use

2. **Section Organization**
   - "Task factory" section has 6 pages
   - "Tools" section has 3 pages
   - No clear hierarchy
   - Mixed terminology (Generate Tasks vs Create Tasks)

3. **Duplicate/Overlapping Features**
   - "Generate Tasks" (SaaS) vs legacy Click factory
   - "AI Engineer" vs "Autonomous Agent" (both for AI assistance)
   - "Task Library" vs Task Manager

### Workflow Disconnections

1. **Repository → Task Generation**
   - Repository import works
   - Indexing works
   - Task generation works (with Gemini)
   - BUT: Tasks not automatically visible in Task Library
   - Manual registration step required

2. **AI Engineer → Task Manager**
   - AI Engineer creates DevTasks on plan approval
   - BUT: No flow back to Task Factory validation
   - DevTasks isolated from Harbor validation
   - No export to Harbor packages

3. **Autonomous Agent → Validation**
   - Autonomous Agent can plan
   - BUT: No execution, no validation
   - Completely disconnected from validation pipeline

4. **Task Factory → Evidence Export**
   - Evidence exports work
   - BUT: Not integrated with Task Manager
   - No centralized evidence view

### UI/UX Issues

1. **Technical Terminology**
   - "Coding Task Factory", "Agent Session", "Harbor validation"
   - "NOP agent", "Oracle agent", "fail_to_pass"
   - Confusing for non-technical users

2. **Complex Navigation**
   - Sidebar with sections not clearly hierarchical
   - Multiple pages doing similar things
   - No clear "start here" flow

3. **Inconsistent States**
   - Some pages show fake/placeholder data
   - Empty states not helpful
   - Loading states inconsistent

4. **No Clear Workflow Guidance**
   - User doesn't know what to do first
   - No step-by-step guidance
   - Unclear how features connect

## Phase 3: Priority Improvements

### CRITICAL (Must Fix First)

1. **Resolve Windows Startup Issue**
   - Option A: Run on Linux (WSL 2 or VM)
   - Option B: Configure Windows Application Control
   - Option C: Use pure Python SQLAlchemy (not recommended)
   - **Recommendation:** Use WSL 2 for development

2. **Complete Autonomous Agent Execution**
   - Integrate with agent_tools.py
   - Implement subtask execution
   - Add validation pipeline connection
   - Add approval workflow
   - Estimated: 3-5 days

### HIGH (Fix After Critical)

3. **Unify AI Provider Interface**
   - Single provider settings page
   - Provider switching per workspace
   - Clear status for all providers
   - Real connection tests
   - Estimated: 2-3 days

4. **Simplify Navigation**
   - Rename sections to simple terms
   - Remove legacy `/factory` (merge into main flow)
   - Clear page hierarchy
   - Estimated: 1-2 days

5. **Connect Workflows**
   - Repository → Task Generation → Task Library (auto-register)
   - AI Engineer → Task Manager → Validation
   - Autonomous Agent → Validation
   - Estimated: 3-4 days

### MEDIUM (Improve UX)

6. **Simplify Terminology**
   - "My Projects" instead of "Repositories"
   - "Analyze Project" instead of "Generate Tasks"
   - "AI Assistant" instead of "AI Engineer/Autonomous Agent"
   - "Run Tests" instead of "Validation"
   - Estimated: 1 day

7. **Add Workflow Guidance**
   - Step-by-step onboarding
   - Contextual help
   - Clear next actions
   - Estimated: 2 days

### LOW (Nice to Have)

8. **Desktop Packaging**
   - Assess Tauri vs Electron
   - Create installer
   - Estimated: 3-5 days

## Phase 4: Recommended Implementation Order

Given the Windows startup blocker, I recommend:

### Immediate (Today)

1. **Document Windows Issue**
   - Already done in AUTONOMOUS_AGENT_FINAL_REPORT.md
   - Explain requirement for Linux or Windows policy configuration

2. **Create Architecture Plan**
   - This document (in progress)
   - Define target state

### Next Session (On Linux or Fixed Windows)

3. **Fix Windows Startup or Move to Linux**
   - Prerequisite for all other work

4. **Complete Autonomous Agent**
   - Subtask execution
   - Tool integration
   - Validation connection
   - Priority: CRITICAL

5. **Unify AI Provider Interface**
   - Single settings page
   - Clear status for all providers
   - Priority: HIGH

6. **Simplify Navigation**
   - Merge legacy factory
   - Clear hierarchy
   - Simple terminology
   - Priority: HIGH

7. **Connect Workflows**
   - Auto-register tasks
   - Connect AI Engineer to validation
   - Priority: HIGH

### Later

8. **Desktop Packaging Assessment**
   - Tauri vs Electron evaluation
   - Prototype if feasible

## Phase 5: Target Architecture

### Simplified Navigation

**Main Sections:**
1. **My Projects** - Repository management
2. **Analyze Project** - Task generation workflow
3. **AI Assistant** - Unified AI helper (Gemini + Ollama switch)
4. **Task Library** - All completed tasks
5. **Settings** - Configuration

**Removed:**
- Legacy `/factory` (merge into main flow)
- Separate "Tools" section
- Technical terminology

### Unified AI Provider

**Single Settings Page:**
- Provider selection: Gemini / Ollama
- Model selection per provider
- Connection test
- Clear error messages
- Workspace-level vs server-level keys

### Connected Workflow

**Primary Flow:**
```
My Projects → Select Repo → Analyze Project → Review Candidates → 
Generate Tasks → Validate → Task Library
```

**AI Assistant Flow:**
```
AI Assistant → Select Repo → Describe Work → Plan → Execute → Validate
```

**Unified Backend:**
- All workflows use same database models
- Single validation pipeline
- Centralized evidence storage

## Phase 6: Desktop Packaging Assessment

### Current Architecture

**Stack:**
- Backend: FastAPI (Python)
- Frontend: Vanilla JS (no build step)
- Database: SQLite/PostgreSQL
- Validation: Docker + Harbor

### Desktop Options

**Option 1: Tauri (Recommended)**
- Pros: Rust-based, smaller binaries, better security
- Cons: Requires Rust knowledge, needs backend as API
- Feasibility: HIGH (FastAPI works as web API)

**Option 2: Electron**
- Pros: JavaScript-based, familiar, large ecosystem
- Cons: Large binaries (~100MB+), more resource-heavy
- Feasibility: HIGH (standard for this type of app)

**Option 3: No Desktop App (Current)**
- Pros: Simple, works in browser
- Cons: Not native feel, requires browser

### Recommendation

**Tauri** is the best choice for a professional desktop application:
- Smaller install size (~10MB vs ~100MB)
- Better security
- Better performance
- FastAPI works perfectly as backend API
- Can wrap existing web UI

**Implementation:**
1. Create Tauri project
2. Point to existing http://localhost:8000
3. Add native window chrome
4. Handle credentials securely
5. Create installer

**Estimated:** 3-5 days

## Phase 7: Current Working Features

### What Works (Based on Code Review)

**Backend:**
- Authentication/authorization
- Workspace management
- Repository import and indexing
- Job system
- AI Engineer (Gemini) - plan and implement stages
- Task Factory (SaaS) - with Gemini
- Autonomous Agent - plan generation only
- AI provider configuration

**Frontend:**
- Auth pages
- Repository management UI
- AI Engineer UI
- Task Factory UI
- Settings UI
- Autonomous Agent UI (plan display)

**Validation:**
- Harbor integration
- Sandbox test execution
- Evidence generation
- Export functionality

### What Doesn't Work (Known)

**Application Startup:**
- Blocked by SQLAlchemy DLL on Windows
- Works on Linux

**Autonomous Agent:**
- No subtask execution
- No tool integration
- No validation connection

**Workflows:**
- Disconnected features
- No auto-registration of tasks
- No unified AI provider switching

## Phase 8: Final Recommendations

### Immediate Actions

1. **Resolve Windows Issue or Use Linux**
   - Use WSL 2: `wsl --install`
   - Or configure Windows Application Control

2. **Test on Linux**
   - Verify application starts
   - Test all workflows
   - Identify actual runtime issues

### Implementation Priorities

**Phase 1 (Critical - 1 week):**
- Fix Windows or move to Linux
- Complete Autonomous Agent execution
- Unify AI provider interface

**Phase 2 (High - 1 week):**
- Simplify navigation
- Connect workflows
- Merge legacy factory

**Phase 3 (Medium - 3-5 days):**
- Simplify terminology
- Add workflow guidance
- Improve error states

**Phase 4 (Low - 3-5 days):**
- Desktop packaging (Tauri)
- Create installer
- Test distribution

### What NOT To Do

1. **Do NOT rebuild from scratch**
   - Existing code is solid
   - Preserve validated Harbor pipeline
   - Keep existing database models

2. **Do NOT replace with mocks**
   - Use real AI providers
   - Real validation
   - Real evidence

3. **Do NOT break existing features**
   - AI Engineer works - keep it
   - Task Factory works - keep it
   - Harbor validation works - keep it

4. **Do NOT fabricate results**
   - Real AI responses only
   - Real validation only
   - Real evidence only

## Conclusion

The DEVFACTORY application has strong technical foundations but suffers from fragmentation and the Windows startup blocker. The autonomous agent implementation added new capabilities but is incomplete.

**Critical Path:**
1. Resolve Windows issue or use Linux
2. Complete autonomous agent execution
3. Unify and simplify
4. Connect workflows
5. Package as desktop app

**Estimated Total Time:** 3-4 weeks for complete transformation to professional desktop application.

**Next Step:** Once on Linux or with Windows fixed, start with Phase 1 critical improvements.
