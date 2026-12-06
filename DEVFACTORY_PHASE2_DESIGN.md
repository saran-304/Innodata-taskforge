# DEVFACTORY Phase 2: Product Design

**Date:** 2026-12-06
**Scope:** Phases 1-5 (Core Functionality)
**Platform:** Web Application (Desktop deferred)
**Strategy:** Merge legacy factory into unified system

---

## Design Principles

1. **Simplicity:** Clean, minimal interface without unnecessary decorative elements
2. **Clarity:** Simple English, no technical jargon, clear labels
3. **Consistency:** Unified navigation, consistent buttons, spacing, typography
4. **Professional:** Engineering software feel, not generic dashboard
5. **Connected:** All features communicate through real backend data
6. **Evidence-Based:** No fake statistics, no fabricated activity

---

## Simplified Navigation Structure

### Current Navigation (Problematic)

```
Task Factory
├── Overview
├── Repositories
├── Generate Tasks
├── Task Library
├── Validation
└── Evidence & Exports

Tools
├── AI Engineer
├── Autonomous Agent
└── Settings

Legacy: /factory (separate dashboard)
```

### New Navigation (Simplified)

```
My Projects
├── Dashboard
├── Projects (Repositories)
└── Analyze (Task Generation)

Tasks
├── Task Library
├── Test Results
└── Export

AI Assistant
├── Plan & Implement
└── Autonomous Agent

Settings
└── Configuration
```

### Route Mapping

| Old Route | New Route | New Label |
|-----------|-----------|-----------|
| overview | dashboard | Dashboard |
| repos | projects | My Projects |
| generate | analyze | Analyze Project |
| library | tasks | Task Library |
| validation | results | Test Results |
| exports | export | Export |
| agents / agent | ai-assistant | AI Assistant |
| autonomous | autonomous | Autonomous Agent |
| settings | settings | Settings |
| /factory | merged | (merged into tasks) |

---

## Page Hierarchy

### Primary Flow: Project → Tasks

```
1. Dashboard (overview)
   └─ Quick stats, recent activity, quick actions

2. My Projects
   ├─ Project list
   ├─ Import repository
   └─ Project details (files, analysis)

3. Analyze Project
   ├─ Step 1: Connect repository
   ├─ Step 2: Run baseline tests
   ├─ Step 3: AI analysis
   ├─ Step 4: Discover candidates
   ├─ Step 5: Select tasks
   ├─ Step 6: Generate & validate
   └─ Step 7: Review results

4. Task Library
   ├─ All tasks (generated + legacy merged)
   ├─ Task details
   ├─ Evidence viewer
   └─ Download packages

5. Test Results
   ├─ Validation history
   ├─ Per-task results
   └─ Evidence logs

6. Export
   ├─ Task packages
   ├─ Evidence reports
   └─ Workspace export
```

### Secondary Flow: AI Assistance

```
7. AI Assistant (Gemini)
   ├─ Plan stage
   ├─ Implement stage
   ├─ Test stage
   └─ Review stage

8. Autonomous Agent (Ollama)
   ├─ Requirements input
   ├─ Plan generation
   ├─ Subtask execution
   ├─ Validation
   └─ History
```

### Configuration

```
9. Settings
   ├─ Workspace settings
   ├─ AI providers (unified)
   ├─ Team members
   └─ Account
```

---

## Simplified Terminology

### Technical → Simple

| Technical Term | Simple Term | Context |
|----------------|-------------|---------|
| Agent Session | Work Session | AI work tracking |
| Coding Task | Task | General reference |
| Harbor validation | Test Validation | Validation process |
| NOP agent | Basic Test | Validation baseline |
| Oracle agent | Reference Solution | Validation reference |
| fail_to_pass | Required Tests | Feature tests |
| pass_to_pass | Regression Tests | Existing tests |
| Repository | Project | User-facing term |
| Commit snapshot | Baseline | Starting point |
| Sandbox run | Test Run | Execution |
| Evidence | Results | Validation output |

### UI Labels

**Buttons:**
- "Generate Tasks" → "Analyze Project"
- "Create Tasks" → "Generate Tasks"
- "Run Validation" → "Run Tests"
- "View Evidence" → "View Results"
- "Export Package" → "Download"

**Status Labels:**
- "validated" → "Tested"
- "pending" → "In Progress"
- "failed" → "Failed"
- "completed" → "Complete"

**Section Headers:**
- "Task Factory" → "My Projects"
- "Tools" → "AI Assistant"
- "Evidence & Exports" → "Export"

---

## Unified AI Provider Interface

### Single Settings Page

**Location:** Settings → AI Providers

**Providers:**
- Gemini (primary)
- Ollama (secondary)
- (Legacy Groq/Anthropic available but deprecated)

**Per-Provider Configuration:**
```
┌─────────────────────────────────────┐
│ AI Providers                         │
├─────────────────────────────────────┤
│ ◉ Gemini (Primary)                  │
│   Model: gemini-2.5-flash            │
│   API Key: ••••••••••••••••         │
│   Status: ✓ Connected                │
│   [Test Connection] [Configure]      │
│                                      │
│ ○ Ollama (Secondary)                 │
│   Model: llama3.2                    │
│   Server: http://localhost:11434     │
│   Status: ✗ Not running               │
│   [Test Connection] [Configure]      │
└─────────────────────────────────────┘
```

**Provider Selection per Feature:**
- AI Engineer: Use Gemini (primary)
- Autonomous Agent: Use Ollama (secondary)
- Task Factory: Use Gemini (primary)
- Fallback: If primary fails, offer to use secondary

**Connection Test:**
- Real API call to provider
- Clear error messages
- Latency measurement
- Model validation

---

## Connected Workflow Design

### End-to-End Data Flow

```
User Action → Backend Job → Database → Frontend Update
```

### Workflow 1: Project to Tasks

```
1. Import Repository
   POST /api/v1/workspaces/{id}/repos
   → Job: repo_jobs.import
   → DB: ConnectedRepository, RepositoryCommit
   → Job: repo_jobs.index
   → DB: RepositoryIndex, RepositoryFile, BlobAnalysis

2. Analyze Project (Baseline)
   POST /api/v1/workspaces/{id}/factory/{repo_id}/baseline
   → Job: factory.baseline
   → Sandbox: Run existing tests
   → DB: FactorySession, evidence files

3. AI Analysis
   POST /api/v1/workspaces/{id}/factory/{session_id}/analyze
   → Job: factory.analyze
   → AI: Gemini analysis
   → DB: FactorySession updated with analysis

4. Discover Candidates
   POST /api/v1/workspaces/{id}/factory/{session_id}/discover
   → Job: factory.discover
   → AI: Gemini proposes candidates
   → DB: Candidate records

5. Select Tasks
   POST /api/v1/workspaces/{id}/factory/{session_id}/select
   → User selects up to 5 candidates
   → DB: Selected candidates marked

6. Generate & Validate
   POST /api/v1/workspaces/{id}/factory/{session_id}/generate
   → Job: factory.generate (per candidate)
   → AI: Gemini writes reference + tests
   → Sandbox: NOP test (must fail)
   → Sandbox: Oracle test (must pass)
   → Sandbox: Regression test (must pass)
   → Sandbox: Repeat test (determinism)
   → Sandbox: Wrong solution test (must reject)
   → DB: CodingTask, ValidationRun, ValidationResult
   → Files: Evidence stored

7. Auto-Register to Library
   → After validation, task auto-registered
   → DB: CodingTask.source = "generated"
   → Visible in Task Library
```

### Workflow 2: AI Assistant to Validation

```
1. AI Engineer - Plan
   POST /api/v1/workspaces/{id}/agent/sessions
   → Job: agent.plan
   → AI: Gemini creates plan
   → DB: AgentSession, AgentStep

2. AI Engineer - Implement
   POST /api/v1/agent/sessions/{id}/implement
   → Job: agent.implement
   → AI: Gemini uses tools (read, write, test)
   → Tools: agent_tools.py (file operations)
   → Sandbox: Test execution
   → DB: AgentSession updated, DevTask created

3. Auto-Validation
   → After implementation, auto-run validation
   → Job: factory.validate (reuse validation pipeline)
   → Sandbox: Full test suite
   → DB: ValidationRun linked to DevTask
   → Frontend: Shows validation results

4. User Approval
   → User reviews validation results
   → Approves or requests changes
   → DB: Approval record
```

### Workflow 3: Autonomous Agent

```
1. Requirements Input
   POST /api/v1/autonomous/sessions
   → Job: autonomous.analyze
   → AI: Ollama creates execution plan
   → DB: AgentSession, subtasks in plan

2. Subtask Execution
   POST /api/v1/autonomous/sessions/{id}/execute
   → Job: autonomous.execute_subtask
   → AI: Ollama executes each subtask
   → Tools: agent_tools.py (file operations)
   → Approval: Request approval for risky ops
   → DB: AgentStep per subtask

3. Validation
   → After each subtask, run validation
   → Sandbox: Test execution
   → DB: ValidationResult linked to subtask

4. Completion
   → All subtasks complete
   → DB: AgentSession.status = "completed"
   → Evidence: Full execution history
```

---

## Legacy Factory Merge Strategy

### Data Migration

**Source:** `click-task-factory/output/` (JSON files)
**Target:** Database tables (CodingTask, ValidationRun)

**Migration Steps:**

1. **Import Click Tasks**
   - Read `output/validation_report.json`
   - For each validated task:
     - Create CodingTask record
     - Set source = "legacy_click"
     - Link to workspace (default workspace)
     - Copy evidence files to data directory

2. **Import Evidence**
   - Copy `validation/runs/` to `<data>/legacy/evidence/`
   - Create ValidationRun records
   - Link to CodingTask

3. **UI Integration**
   - Task Library shows both legacy and generated tasks
   - Filter by source (legacy vs generated)
   - Unified evidence viewer

4. **Remove Legacy UI**
   - Delete `/factory` route
   - Remove legacy dashboard
   - Redirect `/factory` to `/tasks` with message

**Preserve:**
- All validated Harbor packages
- All evidence files
- Validation results
- Task specifications

**Remove:**
- Legacy dashboard UI
- Separate JSON file storage
- Duplicate workflow

---

## UI State Design

### Loading States

**Standard Loading:**
```html
<div class="loading">
  <div class="spinner"></div>
  <p>Loading...</p>
</div>
```

**Progressive Loading (for long jobs):**
```html
<div class="progress">
  <div class="bar" style="width: 45%"></div>
  <p>Analyzing repository (45%)</p>
</div>
```

**Job Status:**
- pending: "Queued"
- running: "In Progress" + progress
- completed: "Complete"
- failed: "Failed" + error message
- cancelled: "Cancelled"

### Empty States

**No Projects:**
```html
<div class="empty">
  <h3>No projects yet</h3>
  <p>Import a repository to get started</p>
  <button class="btn primary">Import Repository</button>
</div>
```

**No Tasks:**
```html
<div class="empty">
  <h3>No tasks generated yet</h3>
  <p>Analyze a project to generate tasks</p>
  <button class="btn primary">Analyze Project</button>
</div>
```

**No AI Provider:**
```html
<div class="empty">
  <h3>No AI provider configured</h3>
  <p>Add an API key to use AI features</p>
  <button class="btn primary">Configure AI Provider</button>
</div>
```

### Error States

**Connection Error:**
```html
<div class="error">
  <h3>Connection failed</h3>
  <p>Could not connect to the server</p>
  <button class="btn">Retry</button>
</div>
```

**Validation Error:**
```html
<div class="error">
  <h3>Validation failed</h3>
  <p>Required tests did not pass</p>
  <details>
    <summary>View error details</summary>
    <pre>...error log...</pre>
  </details>
  <button class="btn">Repair Task</button>
</div>
```

**AI Error:**
```html
<div class="error">
  <h3>AI provider error</h3>
  <p>Gemini API rate limit exceeded</p>
  <p>Please wait a few minutes and try again</p>
  <button class="btn">Retry</button>
</div>
```

### Success States

**Task Generated:**
```html
<div class="success">
  <h3>Task generated successfully</h3>
  <p>3 tasks passed validation</p>
  <button class="btn primary">View Tasks</button>
</div>
```

**Tests Passed:**
```html
<div class="success">
  <h3>All tests passed</h3>
  <p>15/15 tests passed</p>
  <button class="btn primary">View Results</button>
</div>
```

---

## Component Design

### Cards

**Project Card:**
```html
<div class="card project">
  <h3>click (pallets/click)</h3>
  <p class="meta">Python · 8.5.1 · 456 files</p>
  <p class="status">✓ Indexed</p>
  <div class="actions">
    <button class="btn">Analyze</button>
    <button class="btn ghost">View Files</button>
  </div>
</div>
```

**Task Card:**
```html
<div class="card task">
  <h3>click-retry-decorator</h3>
  <p class="meta">Feature · Medium complexity</p>
  <div class="status">
    <span class="badge success">Validated</span>
    <span class="badge">NOP: 0.0</span>
    <span class="badge">Oracle: 1.0</span>
  </div>
  <div class="actions">
    <button class="btn">View Details</button>
    <button class="btn ghost">Download</button>
  </div>
</div>
```

### Buttons

**Primary:**
```html
<button class="btn primary">Analyze Project</button>
```

**Secondary:**
```html
<button class="btn">View Details</button>
```

**Ghost:**
```html
<button class="btn ghost">Cancel</button>
```

**Danger:**
```html
<button class="btn danger">Delete</button>
```

### Forms

**Simple Form:**
```html
<form class="form">
  <label>
    Repository URL
    <input type="url" placeholder="https://github.com/user/repo" required>
  </label>
  <button type="submit" class="btn primary">Import</button>
</form>
```

**Provider Config:**
```html
<form class="form">
  <label>
    API Key
    <input type="password" placeholder="Enter your API key" required>
  </label>
  <label>
    Model
    <select>
      <option>gemini-2.5-flash</option>
      <option>gemini-2.0-flash</option>
    </select>
  </label>
  <button type="submit" class="btn primary">Save</button>
  <button type="button" class="btn ghost">Test Connection</button>
</form>
```

---

## Color Scheme

**Professional Engineering Palette:**

```css
:root {
  /* Primary */
  --color-primary: #2563eb;
  --color-primary-dark: #1d4ed8;
  --color-primary-light: #3b82f6;

  /* Success */
  --color-success: #059669;
  --color-success-light: #10b981;

  /* Warning */
  --color-warning: #d97706;
  --color-warning-light: #f59e0b;

  /* Error */
  --color-error: #dc2626;
  --color-error-light: #ef4444;

  /* Neutral */
  --color-bg: #ffffff;
  --color-bg-alt: #f8fafc;
  --color-border: #e2e8f0;
  --color-text: #0f172a;
  --color-text-muted: #64748b;

  /* Spacing */
  --space-xs: 0.25rem;
  --space-sm: 0.5rem;
  --space-md: 1rem;
  --space-lg: 1.5rem;
  --space-xl: 2rem;

  /* Typography */
  --font-family: system-ui, -apple-system, sans-serif;
  --font-size-sm: 0.875rem;
  --font-size-base: 1rem;
  --font-size-lg: 1.125rem;
  --font-size-xl: 1.25rem;
  --font-size-2xl: 1.5rem;
}
```

**Dark Mode:**
```css
[data-theme="dark"] {
  --color-bg: #0f172a;
  --color-bg-alt: #1e293b;
  --color-border: #334155;
  --color-text: #f8fafc;
  --color-text-muted: #94a3b8;
}
```

---

## Typography Scale

**Headings:**
```css
h1 { font-size: 2rem; font-weight: 700; }
h2 { font-size: 1.5rem; font-weight: 600; }
h3 { font-size: 1.25rem; font-weight: 600; }
h4 { font-size: 1.125rem; font-weight: 500; }
```

**Body:**
```css
p, label, span { font-size: 1rem; line-height: 1.5; }
small { font-size: 0.875rem; }
```

**Code:**
```css
code, pre { font-family: 'SF Mono', 'Consolas', monospace; font-size: 0.875rem; }
```

---

## Responsive Design

**Breakpoints:**
- Mobile: < 640px
- Tablet: 640px - 1024px
- Desktop: > 1024px

**Mobile Adaptations:**
- Sidebar becomes drawer
- Cards stack vertically
- Tables become card lists
- Forms use full width

---

## Accessibility

**Keyboard Navigation:**
- All interactive elements focusable
- Visible focus indicators
- Skip to main content link

**Screen Readers:**
- Semantic HTML
- ARIA labels where needed
- Alt text for images
- Error announcements

**Color Contrast:**
- WCAG AA compliant (4.5:1)
- Not color-dependent for meaning

---

## Performance

**Optimizations:**
- Lazy load images
- Debounce search inputs
- Paginate large lists
- Cache API responses
- Minimize JavaScript

**Loading Strategy:**
- Critical CSS inline
- Defer non-critical JS
- Progressive enhancement

---

## Phase 2 Conclusion

This design provides:
- ✅ Simple, clean interface
- ✅ Clear navigation hierarchy
- ✅ Unified AI provider interface
- ✅ Connected workflows with real data flow
- ✅ Legacy factory merged into main system
- ✅ Simplified terminology
- ✅ Professional engineering feel
- ✅ Accessible and responsive

**Next:** Phase 3 - Connect Complete Workflow (implementation)

---

## Implementation Order

Given Phases 1-5 scope:

1. **Phase 3:** Connect Complete Workflow
   - Implement auto-registration of tasks
   - Connect AI Engineer to validation
   - Connect Autonomous Agent to validation
   - Merge legacy factory data

2. **Phase 4:** Real AI Integration
   - Unify AI provider interface
   - Implement provider switching
   - Add connection tests
   - Improve error handling

3. **Phase 5:** Autonomous AI Software Engineer
   - Complete subtask execution
   - Integrate tools
   - Add validation connection
   - Implement approval workflow

4. **Phase 8:** Simple User Experience (merged with Phase 3)
   - Apply simplified terminology
   - Implement new navigation
   - Update UI components
   - Add workflow guidance

**Estimated Time:** 2-3 weeks for Phases 3-5 implementation on Linux.
