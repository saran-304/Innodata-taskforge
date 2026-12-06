# DEVFACTORY Transformation Implementation Plan

## Current Blocker

**Application cannot start on Windows** due to SQLAlchemy Cython DLL blocking issue. This prevents end-to-end testing of the web application.

**Workaround:** Use WSL 2 or Linux for development, or configure Windows Application Control policies.

## Implementation Strategy

Given the blocker, I'll implement improvements that:
1. Can be designed without running the full app
2. Can be tested with unit tests
3. Don't require full web UI verification
4. Can be verified by code inspection

## Phase 1: Complete Autonomous Agent Execution (CRITICAL)

### What Needs Implementation

**Current State:**
- Plan generation works (Ollama integration complete)
- No subtask execution
- No tool integration
- No validation connection

### Implementation Tasks

#### 1.1 Integrate agent_tools.py for File Operations

**File:** `backend/app/saas/autonomous_agent.py`

Add functions:
- `execute_subtask()` - Main subtask execution
- `read_file_tool()` - Read repository files
- `write_file_tool()` - Write code changes
- `run_tests_tool()` - Execute tests in sandbox
- All with proper permission checks

**Integration:**
- Reuse existing `agent_tools.py` classes
- Use existing `Toolbox` and `WorkView`
- Leverage existing validation in `sandbox.py`

#### 1.2 Add Validation Pipeline Connection

**File:** `backend/app/saas/autonomous_agent.py`

Add functions:
- `validate_subtask()` - Run validation after subtask
- `check_validation_criteria()` - Verify acceptance criteria
- Use existing `sandbox.py` for test execution
- Store validation results in AgentStep

#### 1.3 Implement Approval Workflow

**File:** `backend/app/saas/routes_autonomous.py`

Add endpoints:
- `POST /autonomous/sessions/{id}/subtasks/{subtask_id}/approve` - Approve risky operation
- `POST /autonomous/sessions/{id}/subtasks/{subtask_id}/reject` - Reject
- Check approval before executing destructive operations

**Risky Operations:**
- File deletions
- Git operations (push, PR)
- Database modifications
- Large file changes (>10 files)

#### 1.4 Add Git Operations

**File:** `backend/app/saas/autonomous_agent.py`

Add functions:
- `create_branch()` - Create feature branch
- `commit_changes()` - Commit with message
- `generate_patch()` - Create diff for review
- Use existing `gitsafe.py` functions

### Estimated Time: 3-4 days

### Testing Approach
- Unit tests for each new function
- Mock Ollama responses
- Mock sandbox results
- Verify logic without full app startup

## Phase 2: Unify AI Provider Interface (HIGH)

### What Needs Unification

**Current State:**
- Gemini: AI Engineer, Task Factory
- Ollama: Autonomous Agent (incomplete)
- Groq/Anthropic: Legacy pipeline
- No unified interface

### Implementation Tasks

#### 2.1 Create Unified Provider Settings

**File:** `backend/app/saas/routes_ai.py` (modify)

Add endpoints:
- `GET /api/v1/workspaces/{id}/ai/providers` - List all providers
- `POST /api/v1/workspaces/{id}/ai/providers/{provider}/test` - Test any provider
- Unified status response format

**Provider Types:**
- gemini
- ollama
- groq
- anthropic

#### 2.2 Update Agent Provider Resolution

**File:** `backend/app/saas/agent.py` (modify)

Add:
- Provider selection logic
- Fallback to secondary provider if primary fails
- Workspace-level provider preference

#### 2.3 Update Autonomous Agent Provider

**File:** `backend/app/saas/autonomous_agent.py` (modify)

Add:
- Provider selection (prefer Ollama, fallback to Gemini)
- Unified configuration loading
- Consistent error handling

### Estimated Time: 2-3 days

### Testing Approach
- Unit tests for provider switching logic
- Mock responses for each provider
- Verify fallback behavior

## Phase 3: Simplify Navigation (HIGH)

### What Needs Simplification

**Current Issues:**
- Multiple entry points (/, /app, /factory)
- Confusing sections
- Technical terminology
- Duplicate features

### Implementation Tasks

#### 3.1 Rename Sections

**File:** `frontend/site/assets/js/app.js` (modify)

**Current → New:**
- "Task factory" → "My Projects"
- "Tools" → "AI Assistant"
- Keep "Settings"

**Page Renames:**
- "Repositories" → "My Projects"
- "Generate Tasks" → "Analyze Project"
- "AI Engineer" → "AI Assistant" (merge with Autonomous)
- "Task Library" → "Task Library" (keep)
- "Validation" → "Test Results" (simplify)
- "Evidence & Exports" → "Export" (simplify)

#### 3.2 Remove Legacy Factory

**File:** `frontend/site/assets/js/app.js` (modify)

Remove:
- `factory` route and page
- Legacy factory dashboard

Redirect:
- `/factory` → `/` with message about using main flow

#### 3.3 Merge AI Engineer and Autonomous

**File:** `frontend/site/assets/js/pages/` (new file)

Create unified `ai_assistant.js`:
- Provider selector (Gemini/Ollama)
- Single workflow UI
- Simplified terminology
- Combine best of both interfaces

### Estimated Time: 1-2 days

### Testing Approach
- Visual inspection of UI
- Verify all routes work
- Check for broken links

## Phase 4: Connect Workflows (HIGH)

### What Needs Connection

**Current Disconnections:**
- Task generation → Task Library (manual registration)
- AI Engineer → Validation (isolated)
- Autonomous Agent → Validation (no connection)

### Implementation Tasks

#### 4.1 Auto-Register Generated Tasks

**File:** `backend/app/saas/routes_factory.py` (modify)

Add:
- Auto-registration option in `factory.validate` job
- Copy generated tasks to CodingTask table
- Link to ValidationRun
- Update task status automatically

#### 4.2 Connect AI Engineer to Validation

**File:** `backend/app/saas/agent.py` (modify)

Add:
- After implementation stage, run validation
- Use existing `sandbox.py`
- Store validation results in AgentSession
- Update DevTask with validation status

#### 4.3 Connect Autonomous Agent to Validation

**File:** `backend/app/saas/autonomous_agent.py` (modify)

Add:
- After subtask execution, run validation
- Use existing `sandbox.py`
- Store validation results
- Update subtask status

### Estimated Time: 3-4 days

### Testing Approach
- Unit tests for validation triggers
- Mock sandbox results
- Verify database updates

## Phase 5: Simplify Terminology (MEDIUM)

### What Needs Simplification

**Current Issues:**
- "Coding Task Factory", "Agent Session", "Harbor validation"
- "NOP agent", "Oracle agent", "fail_to_pass"
- Technical jargon everywhere

### Implementation Tasks

#### 5.1 UI Labels

**File:** `frontend/site/assets/js/pages/*.js` (modify)

**Replacements:**
- "Agent Session" → "Work Session"
- "Coding Task" → "Task"
- "Harbor validation" → "Test Validation"
- "NOP agent" → "Basic Test"
- "Oracle agent" → "Reference Solution"
- "fail_to_pass" → "Required Tests"
- "pass_to_pass" → "Regression Tests"

#### 5.2 API Responses

**File:** Backend route files (modify)

Simplify:
- Technical field names in JSON responses
- Add human-readable labels
- Keep internal fields for compatibility

### Estimated Time: 1 day

### Testing Approach
- Code review
- Verify UI displays correctly
- Check API backward compatibility

## Phase 6: Desktop Packaging (LOW)

### Assessment

Given Windows startup issue, desktop packaging is lower priority.

### Options

**Tauri (Recommended):**
- Rust-based, ~10MB binaries
- FastAPI as backend API
- Wrap existing web UI
- 3-5 days implementation

**Electron:**
- JavaScript-based, ~100MB+ binaries
- More resource-heavy
- 3-5 days implementation

**Recommendation:**
Postpone until after web application is fully functional and tested on Linux.

## Immediate Next Steps

### Without Running the Application

I can implement:

1. **Phase 1: Complete Autonomous Agent Execution**
   - Write subtask execution code
   - Write tool integration code
   - Write validation connection code
   - Write approval workflow code
   - Write unit tests
   - All based on code inspection of existing patterns

2. **Phase 2: Unify AI Provider Interface**
   - Write unified provider settings code
   - Write provider switching logic
   - Write unit tests

3. **Phase 3: Simplify Navigation**
   - Rename sections in frontend
   - Remove legacy factory
   - Create unified AI assistant page
   - Visual inspection only

### With Running Application (On Linux or Fixed Windows)

4. **Phase 4: Connect Workflows**
   - Requires app to test
   - Requires validation pipeline to test
   - Requires database to test

5. **Phase 5: Simplify Terminology**
   - Requires app to test UI
   - Requires API to test

6. **Phase 6: Desktop Packaging**
   - Requires working app to package

## Proposed Approach

Given the Windows blocker, I recommend:

**Option A: Continue with Design and Code Implementation**
- Implement Phases 1-3 based on code inspection
- Write comprehensive unit tests
- Provide detailed implementation
- User tests on Linux later

**Option B: Switch to Linux Development Environment**
- Use WSL 2
- Install dependencies
- Test full application
- Implement and verify end-to-end

**Option C: Fix Windows Application Control**
- Configure Windows Defender Application Control
- Allow SQLAlchemy Cython DLL
- Test on Windows
- Implement and verify end-to-end

## My Recommendation

**Option A** is the most practical:
- I can implement substantial improvements now
- Code will be based on solid understanding of existing patterns
- Unit tests will verify logic
- User can test end-to-end on Linux when ready
- Progress is not blocked by platform issues

**Do you want me to:**
1. **Implement Phase 1-3** (design and code based on inspection)
2. **Wait for you to set up Linux/fix Windows** then implement with testing
3. **Focus on a different subset** (specify which phases)

I'll proceed with whichever approach you prefer.
