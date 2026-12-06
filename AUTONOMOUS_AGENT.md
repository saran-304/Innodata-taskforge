# Autonomous Task Agent Documentation

## Overview

The Autonomous Task Agent is a new AI-powered agent integrated into DEVFACTORY that uses Ollama (local or self-hosted LLM) for autonomous task automation. It provides a simpler, more automated workflow compared to the existing AI Engineer (which uses Gemini).

## Key Differences from AI Engineer

| Feature | AI Engineer (Gemini) | Autonomous Agent (Ollama) |
|---------|---------------------|---------------------------|
| AI Provider | Google Gemini (cloud) | Ollama (local/self-hosted) |
| Workflow | Multi-stage with human approvals at each step | Simplified: requirements → plan → execute |
| Purpose | Development assistance with explicit human control | Task automation with reduced manual intervention |
| Complexity | Full tool-calling with read/write tools | Focused on planning and task breakdown |
| Cost | Cloud API costs | Free with local Ollama |

## Architecture

### Components

1. **Ollama Provider** (`backend/app/saas/ollama.py`)
   - HTTP-based client for Ollama API
   - Error classification and retry logic
   - Token usage tracking
   - Model validation against allowlist

2. **Autonomous Agent** (`backend/app/saas/autonomous_agent.py`)
   - Core agent logic for task automation
   - Workflow: NEW → ANALYZING → PLANNED → EXECUTING → VALIDATING → COMPLETED
   - Subtask management and execution
   - JSON-based tool response parsing

3. **API Routes** (`backend/app/saas/routes_autonomous.py`)
   - `/api/v1/workspaces/{id}/autonomous/status` - Provider status
   - `/api/v1/workspaces/{id}/autonomous/sessions` - Create session
   - `/api/v1/autonomous/sessions/{id}` - Get session details
   - `/api/v1/autonomous/sessions/{id}/cancel` - Cancel running session

4. **Frontend** (`frontend/site/assets/js/pages/autonomous.js`)
   - Session list and creation
   - Plan display
   - Activity timeline
   - Ollama status card

## Configuration

### Environment Variables

Add to `.env`:

```bash
# Ollama API URL (default: http://localhost:11434)
OLLAMA_API_URL=http://localhost:11434

# Default model for autonomous agent
OLLAMA_MODEL=llama3.2

# Allowed models (comma-separated)
OLLAMA_ALLOWED_MODELS=llama3.2,llama3.1,llama3,mistral,codellama,deepseek-coder,qwen2.5-coder

# Minimum seconds between Ollama requests
OLLAMA_MIN_INTERVAL_S=0.5

# Token budget per autonomous agent session
AUTONOMOUS_AGENT_MAX_TOKENS=500000
```

### Ollama Setup

1. Install Ollama:
   ```bash
   # Linux/macOS
   curl -fsSL https://ollama.com/install.sh | sh

   # Windows: Download from https://ollama.com/download
   ```

2. Pull a model:
   ```bash
   ollama pull llama3.2
   ```

3. Verify it's running:
   ```bash
   ollama list
   curl http://localhost:11434/api/tags
   ```

## Workflow

### 1. Create Session

User provides:
- Repository (must be indexed)
- Requirements (10-5000 characters)

The agent:
- Creates an `AgentSession` with `purpose="autonomous"`
- Immediately starts the `autonomous.analyze` job

### 2. Analyze Requirements

The agent:
- Reads the repository structure
- Analyzes requirements
- Generates an execution plan with subtasks
- Identifies risks and validation criteria
- Stores the plan in the session

### 3. Plan Review

User can:
- Review the generated plan
- See subtasks, risks, and validation criteria
- Cancel if needed

### 4. Execute Subtasks (Not Yet Implemented)

Planned execution:
- Each subtask runs sequentially
- Tool calls for reading files, writing code, running tests
- Human approval for risky operations
- Progress tracking in activity timeline

### 5. Validation (Not Yet Implemented)

Planned validation:
- Run tests in Docker sandbox
- Check validation criteria
- Mark subtasks as completed/failed
- Report final results

## Current Implementation Status

### ✅ Completed

- Ollama provider with HTTP client
- Error classification and retry logic
- Session creation and management
- Requirements analysis and plan generation
- API routes for all session operations
- Frontend interface with status cards
- Activity timeline display
- Cancellation support
- Basic tests for Ollama provider
- Configuration in `.env.example`

### ⏳ Partially Implemented

- Plan generation (JSON parsing works, but limited to analysis stage)
- Subtask data structures (defined but not yet executed)

### ❌ Not Yet Implemented

- Subtask execution
- Tool integration (read/write tools from agent_tools.py)
- Test execution in sandbox
- Validation pipeline integration
- Human approval workflow for risky operations
- File modification capabilities
- Git operations for changes
- Error recovery and retry for failed subtasks

## Usage

### Starting the Autonomous Agent

1. Ensure Ollama is running and a model is pulled
2. Configure `OLLAMA_API_URL` in `.env` (if not localhost:11434)
3. Navigate to "Autonomous Agent" in the DEVFACTORY UI
4. Select a repository
5. Enter requirements (e.g., "Add user authentication with JWT tokens")
6. Click "Start autonomous task"
7. Review the generated plan
8. Monitor activity timeline

### Example Requirements

```
Add user authentication to the application. Users should be able to:
- Register with email and password
- Login with email and password
- Logout
- Reset password via email

Use JWT tokens for session management. Store passwords using bcrypt.
Add appropriate tests for all authentication endpoints.
```

## Testing

### Running Tests

```bash
# Test Ollama provider (no dependencies)
cd click-task-factory/backend/app/saas
python -m pytest test_ollama.py -v

# Test autonomous agent (requires full stack - may skip on Windows)
python -m pytest test_autonomous_agent.py -v
```

### Test Coverage

- Ollama provider: 12 tests (all passing)
- Autonomous agent: 13 tests (2 passing, 11 skipped due to dependencies on Windows)

## API Reference

### GET /api/v1/workspaces/{workspace_id}/autonomous/status

Returns Ollama provider status:
```json
{
  "provider": "ollama",
  "configured": true,
  "model": "llama3.2",
  "api_url": "http://localhost:11434",
  "connected": true,
  "last_error": "",
  "ready": true,
  "allowed_models": ["llama3.2", "llama3.1", ...]
}
```

### POST /api/v1/workspaces/{workspace_id}/autonomous/sessions

Create a new autonomous agent session:
```json
{
  "repository_id": 1,
  "requirements": "Add user authentication..."
}
```

Returns session details with plan.

### GET /api/v1/autonomous/sessions/{session_id}

Get full session details including plan and activity timeline.

### POST /api/v1/autonomous/sessions/{session_id}/cancel

Cancel a running session.

## Limitations

1. **No Ollama Integration in Original Codebase**
   - The original project used Gemini only
   - Ollama integration is new and separate
   - Does not replace existing Gemini AI Engineer

2. **Execution Not Yet Implemented**
   - Plan generation works
   - Subtask execution is planned but not coded
   - Requires integration with existing agent_tools.py

3. **No Docker Integration for Ollama**
   - Ollama must run on the host or a separate service
   - Not containerized with DEVFACTORY
   - User must manage Ollama separately

4. **Model Quality**
   - Results depend on Ollama model capabilities
   - llama3.2 may not match Gemini's code generation quality
   - Users should test with different models

5. **Windows DLL Issues**
   - SQLAlchemy Cython extensions may fail on Windows with Application Control policies
   - Tests skip on Windows due to this
   - Full integration testing requires Linux or proper Windows configuration

## Future Enhancements

1. **Subtask Execution**
   - Integrate with agent_tools.py for file operations
   - Add test execution in sandbox
   - Implement retry logic for failed subtasks

2. **Approval Workflow**
   - Human approval before risky operations
   - Approval for git operations (push, PR)
   - Approval for destructive changes

3. **Advanced Planning**
   - Multi-round plan refinement
   - Dependency detection between subtasks
   - Parallel subtask execution where safe

4. **Model Selection**
   - UI for selecting Ollama model per session
   - Model comparison and recommendations
   - Automatic model selection based on task type

5. **Integration with Task Factory**
   - Generate Harbor tasks from autonomous agent output
   - Use autonomous agent for task discovery
   - Export plans as structured tasks

## Security Considerations

1. **Ollama Access**
   - Ollama API is typically unauthenticated
   - Ensure Ollama is not exposed publicly
   - Use firewall rules to restrict access

2. **Token Budget**
   - Enforces limits to prevent runaway costs
   - Configurable via `AUTONOMOUS_AGENT_MAX_TOKENS`
   - Monitors both input and output tokens

3. **File Operations**
   - When implemented, will use existing agent_tools.py restrictions
   - No shell access
   - Secret file detection
   - Path validation

4. **Code Execution**
   - Tests run in Docker sandbox (when implemented)
   - No code execution on host
   - Network isolation in sandbox

## Troubleshooting

### Ollama Connection Failed

- Check Ollama is running: `ollama list`
- Verify URL in `.env`: `OLLAMA_API_URL`
- Test connection: `curl http://localhost:11434/api/tags`
- Check firewall rules

### Model Not Found

- Pull the model: `ollama pull llama3.2`
- Check `OLLAMA_ALLOWED_MODELS` in `.env`
- Verify model name matches exactly

### Plan Generation Fails

- Check requirements are valid (10-5000 characters)
- Verify repository is indexed
- Check Ollama model is responding
- Review activity timeline for errors

### Tests Skip on Windows

- SQLAlchemy Cython extensions may be blocked
- This is a Windows security policy issue
- Tests pass on Linux or with proper policy configuration
- Core functionality still works on Windows

## References

- Ollama Documentation: https://ollama.com/docs
- Ollama API: https://github.com/ollama/ollama/blob/main/docs/api.md
- DEVFACTORY Architecture: ARCHITECTURE.md
- AI Engineer Documentation: See `backend/app/saas/agent.py`
