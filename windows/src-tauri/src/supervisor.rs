use base64::engine::general_purpose::{STANDARD, URL_SAFE_NO_PAD};
use base64::Engine;
use rand::RngCore;
use serde::{Deserialize, Serialize};
use std::io::{BufRead, BufReader, Read, Write};
use std::path::PathBuf;
use std::sync::Arc;
use std::time::Duration;
use tokio::sync::Mutex;
use zeroize::Zeroizing;

#[cfg(windows)]
use std::os::windows::ffi::OsStrExt;
#[cfg(windows)]
use std::os::windows::io::{AsRawHandle, FromRawHandle, OwnedHandle};

const MAX_READY_LINE_BYTES: usize = 4096;
const MAX_BINARY_RESPONSE_BYTES: usize = 32 * 1024 * 1024;
/// As much as the helper takes at once.
const MAX_GIVEN_PART_BYTES: usize = 8 << 20;
const STARTUP_TIMEOUT_SECS: u64 = 20;
const SHUTDOWN_GRACE_MS: u32 = 8_000;

/// Credential-free server status safe to serialize to the WebView and events.
#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PublicServerStatus {
    pub online: bool,
    pub managed_by_app: bool,
    pub last_error: Option<String>,
}

/// Strictly private supervisor session. Intentionally omits `Serialize` and `Debug`
/// so credentials can never leak across IPC, logs, or debug output.
struct PrivateServerSession {
    port: u16,
    bearer: Zeroizing<String>,
    app_secret: Zeroizing<String>,
    generation: u64,
    process: ManagedProcess,
}

#[derive(Clone)]
pub struct InternalAuthTarget {
    pub port: u16,
    pub bearer: Zeroizing<String>,
    pub app_secret: Zeroizing<String>,
    pub generation: u64,
}

/// Closed set of approved HTTP API operations exposed to the trusted main WebView.
/// Every variant maps to a fixed HTTP method + strictly validated loopback path
/// verified against `server/hypergravity_server/`.
#[derive(Deserialize)]
#[serde(tag = "operation", rename_all = "snake_case")]
pub enum ApiCall {
    // --- Files that go along with a message ---
    BeginGiven { name: String, size: u64 },
    AddGiven { id: String, at: u64, data_base64: String },
    DropGiven { id: String },

    // --- Core, Health, Doctor, Storage, Diagnostics, Updates, Overview, Glance, Widgets, Keys, Sure ---
    Health,
    Status,
    GetDoctor,
    RepairDoctor {
        action: String,
        #[serde(default)]
        confirm: bool,
    },
    GetStorage,
    CompactStorage {
        kind: String,
        #[serde(default)]
        path: Option<String>,
        #[serde(default)]
        confirm: bool,
    },
    GetDiagnostics,
    GetUpdateActivity,
    GetPending,
    GetGlance,
    ListWidgets,
    PutWidget {
        slot: String,
        payload: serde_json::Value,
    },
    DeleteWidget {
        slot: String,
    },
    GetKeys,
    UpdateKeys {
        payload: serde_json::Value,
    },
    ListSnippets,
    SaveSnippet {
        payload: serde_json::Value,
    },
    CheckSure {
        method: String,
        path: String,
        #[serde(default)]
        body: Option<serde_json::Value>,
    },
    Workspaces {
        path: Option<String>,
    },
    WorkspacesSuggested,
    WorkspacesStarters {
        path: String,
    },

    // --- Settings, Permissions, Pairing, Devices, Computer Use, Screen ---
    GetSettings,
    UpdateSettings {
        patch: serde_json::Value,
    },
    PairingPlaces,
    CreatePairing {
        #[serde(default)]
        kind: Option<String>,
        #[serde(default)]
        rights: Option<String>,
    },
    CancelPairing,
    RotatePairing,
    Devices,
    GetDeviceMe,
    UpdateDevice {
        id: String,
        patch: serde_json::Value,
    },
    RevokeDevice {
        id: String,
    },
    StartLmStudio,
    GetPermissions,
    UpdatePermissions {
        states: serde_json::Value,
    },
    GetPermissionFolders,
    CheckPermissionFolder {
        key: String,
    },
    GetComputer {
        /// Checks this permission anew instead of telling what was known.
        #[serde(default)]
        need: Option<String>,
    },
    UpdateComputer {
        patch: serde_json::Value,
    },
    RequestComputerPermission {
        ask: String,
    },
    ListComputerApps {
        #[serde(default)]
        search: Option<String>,
    },
    GetComputerActive {
        #[serde(default)]
        wait: bool,
    },
    StopComputer,
    ListComputerGrants,
    RevokeComputerGrant {
        payload: serde_json::Value,
    },
    ListComputerLearned,
    DeleteComputerLearned {
        id: String,
    },
    GetSessionComputer {
        id: String,
        #[serde(default)]
        last: Option<u32>,
    },
    UpdateSessionComputer {
        id: String,
        #[serde(default)]
        is_on: Option<bool>,
        #[serde(default)]
        strict: Option<bool>,
    },
    FrontSessionComputer {
        id: String,
        #[serde(default)]
        app: Option<String>,
        #[serde(default)]
        live: bool,
        #[serde(default)]
        strict: Option<bool>,
    },
    AllowSessionComputer {
        id: String,
        what: String,
        until: String,
    },
    ForbidSessionComputer {
        id: String,
        what: String,
    },
    GetSessionComputerPicture {
        id: String,
        /// One that was kept. Without a name it is the window as it is now.
        #[serde(default)]
        name: Option<String>,
    },
    ReportPresence {
        active: bool,
        #[serde(default)]
        session_id: Option<String>,
        idle_seconds: f64,
    },
    GetScreenCheck,
    GetScreenStatus {
        device: String,
    },
    UpdateScreenGrant {
        device: String,
        mode: String,
    },

    // --- Night Shift, Weekly Report, Workers (Usage & Plan Limits) ---
    GetNight,
    GetNightPlan,
    AddNightTask {
        payload: serde_json::Value,
    },
    DeleteNightTask {
        id: String,
    },
    ReorderNightPlan {
        ids: Vec<String>,
    },
    UpdateNightSettings {
        patch: serde_json::Value,
    },
    StartNight {
        plan_hash: String,
    },
    PauseNight,
    StopNight,
    GetNightReport {
        #[serde(default)]
        shift_id: Option<String>,
    },
    MarkNightReportSeen {
        #[serde(default)]
        shift_id: Option<String>,
    },
    GetWeek {
        #[serde(default)]
        days: Option<u32>,
        #[serde(default)]
        path: Option<String>,
        #[serde(default)]
        project: Option<String>,
    },
    GetWeekItems {
        metric: String,
        #[serde(default)]
        days: Option<u32>,
        #[serde(default)]
        path: Option<String>,
        #[serde(default)]
        project: Option<String>,
        #[serde(default)]
        limit: Option<u32>,
        #[serde(default)]
        offset: Option<u32>,
    },
    GetWorkers {
        #[serde(default)]
        path: Option<String>,
        #[serde(default)]
        days: Option<u32>,
    },
    GetWorkerRuns {
        #[serde(default)]
        agent: Option<String>,
        #[serde(default)]
        path: Option<String>,
        #[serde(default)]
        days: Option<u32>,
        #[serde(default)]
        limit: Option<u32>,
        #[serde(default)]
        offset: Option<u32>,
    },
    UpdateWorkerSettings {
        patch: serde_json::Value,
    },

    // --- Models (Complete Local Model Store) ---
    Models {
        #[serde(default)]
        refresh: bool,
    },
    LoadModel {
        model_id: String,
        #[serde(default = "default_context_length")]
        context_length: u32,
    },
    UnloadModels,
    GetModelsLoading,
    CancelModelLoad,
    ReadyModel {
        payload: serde_json::Value,
    },
    GetModelSettings,
    UpdateModelSettings {
        patch: serde_json::Value,
    },
    AddModelPlace {
        path: String,
    },
    RemoveModelPlace {
        path: String,
    },
    SuggestedModels,
    SearchModels {
        #[serde(default)]
        q: String,
    },
    ListModelDownloads,
    StartModelDownload {
        repo: String,
        #[serde(default)]
        variant: Option<String>,
    },
    GetHelperModel {
        model_id: String,
    },
    ControlModelDownload {
        id: String,
        action: String,
    },
    TrashModel {
        model_id: String,
        #[serde(default)]
        confirmed: bool,
    },
    RevealModel {
        model_id: String,
    },

    // --- Agents, Accounts, ACP, Custom Endpoints, External MCP, Agent Updates ---
    Agents {
        #[serde(default)]
        again: bool,
        #[serde(default)]
        in_view: bool,
        #[serde(default)]
        installable: bool,
        #[serde(default)]
        for_message: Option<String>,
    },
    AddAgentAccount {
        kind: String,
        label: String,
    },
    DeleteAgentAccount {
        id: String,
    },
    AddAcpAgent {
        name: String,
        command: String,
        #[serde(default)]
        args: Vec<String>,
    },
    DeleteAcpAgent {
        id: String,
    },
    CreateEndpoint {
        payload: serde_json::Value,
    },
    UpdateEndpoint {
        id: String,
        patch: serde_json::Value,
    },
    DeleteEndpoint {
        id: String,
    },
    TestEndpoint {
        id: String,
    },
    SignInAgent {
        id: String,
        on: String,
    },
    SignOutAgent {
        id: String,
    },
    SignInAgentTerminal {
        id: String,
    },
    GetAgentUpdate {
        id: String,
    },
    UpdateAgent {
        id: String,
    },
    InstallAgent {
        id: String,
    },
    GetExternalMcp,
    UpdateExternalMcp {
        enabled: bool,
    },
    RotateExternalMcp,
    ResolveMcpRequest {
        id: String,
        #[serde(default)]
        decision: Option<String>,
        #[serde(default)]
        answer: Option<String>,
    },

    // --- Tools, MCP Servers, Skills, Web Search, MCP Apps ---
    ListTools {
        #[serde(default)]
        project: Option<String>,
    },
    UpdateWebTool {
        patch: serde_json::Value,
    },
    SetWebToolSecret {
        payload: serde_json::Value,
    },
    GetToolServer {
        id: String,
    },
    CreateToolServer {
        payload: serde_json::Value,
    },
    UpdateToolServer {
        id: String,
        patch: serde_json::Value,
    },
    DeleteToolServer {
        id: String,
    },
    StopToolServer {
        id: String,
    },
    RetryToolServer {
        id: String,
    },
    SetToolServerSecret {
        id: String,
        payload: serde_json::Value,
    },
    StartToolServerSignIn {
        id: String,
    },
    CancelToolServerSignIn {
        id: String,
    },
    GetSkill {
        id: String,
        #[serde(default)]
        project: Option<String>,
    },
    UpdateSkill {
        id: String,
        patch: serde_json::Value,
        #[serde(default)]
        project: Option<String>,
    },
    AddSkillFolder {
        path: String,
    },
    RemoveSkillFolder {
        path: String,
    },
    RevealSkill {
        id: String,
    },
    GetMcpApp {
        server: String,
        uri: String,
        #[serde(default)]
        session: Option<String>,
    },
    CallMcpApp {
        payload: serde_json::Value,
    },

    // --- Environment Variables & Secrets ---
    GetEnv {
        #[serde(default)]
        session: Option<String>,
        #[serde(default)]
        project: Option<String>,
    },
    ShowEnvValue {
        #[serde(default)]
        session: Option<String>,
        #[serde(default)]
        project: Option<String>,
        path: String,
        name: String,
    },
    SaveEnv {
        #[serde(default)]
        session: Option<String>,
        #[serde(default)]
        project: Option<String>,
        payload: serde_json::Value,
    },
    PasteEnv {
        #[serde(default)]
        session: Option<String>,
        #[serde(default)]
        project: Option<String>,
        path: String,
        text: String,
        #[serde(default)]
        replaces: Vec<String>,
    },
    MakeEnvFromExample {
        #[serde(default)]
        session: Option<String>,
        #[serde(default)]
        project: Option<String>,
        #[serde(default)]
        path: Option<String>,
    },
    ListKeptEnv {
        #[serde(default)]
        session: Option<String>,
        #[serde(default)]
        project: Option<String>,
    },
    RestoreKeptEnv {
        id: String,
        #[serde(default)]
        session: Option<String>,
        #[serde(default)]
        project: Option<String>,
        #[serde(default)]
        names: Option<Vec<String>>,
    },
    AnswerSecret {
        id: String,
        #[serde(default)]
        value: Option<String>,
        #[serde(default)]
        refused: bool,
    },

    // --- Places, SSH, Tunnels, Session Moves, Cloud, Imports, Hosts/Trackers, Voices ---
    ListPlaces,
    GetPlace {
        id: String,
    },
    AddMacPlace {
        uri: String,
    },
    AddSshPlace {
        host: String,
        #[serde(default)]
        name: Option<String>,
    },
    InstallPlaceHelper {
        id: String,
        #[serde(default)]
        payload: serde_json::Value,
    },
    RemovePlaceHelper {
        id: String,
        #[serde(default)]
        confirmed: bool,
    },
    RemovePlace {
        id: String,
    },
    AddPlacePort {
        id: String,
        port: u16,
        #[serde(default)]
        session_id: Option<String>,
    },
    RemovePlacePort {
        id: String,
        tunnel_id: String,
    },
    MoveSession {
        id: String,
        payload: serde_json::Value,
    },
    ReclaimSession {
        id: String,
        #[serde(default)]
        payload: Option<serde_json::Value>,
    },
    ListCloudFolders,
    ListCloudSessions {
        folder: String,
        #[serde(default)]
        inspect: bool,
    },
    PushCloud {
        payload: serde_json::Value,
    },
    StartCloud {
        payload: serde_json::Value,
    },
    SendCloud {
        id: String,
        text: String,
    },
    BringCloud {
        id: String,
        branch: String,
        #[serde(default)]
        commit: Option<String>,
    },
    ListImports {
        #[serde(default)]
        q: Option<String>,
        #[serde(default)]
        source: Option<String>,
        #[serde(default)]
        offset: Option<u32>,
        #[serde(default)]
        limit: Option<u32>,
    },
    ScanImports,
    ContinueImport {
        id: String,
        #[serde(default)]
        payload: Option<serde_json::Value>,
    },
    ClearImportIndex,
    ListHosts,
    SignInHost {
        kind: String,
    },
    CancelHostSignIn {
        kind: String,
    },
    SaveHostToken {
        kind: String,
        payload: serde_json::Value,
    },
    ListVoices,
    SetVoiceChoice {
        voice: String,
        #[serde(default = "default_voice_speed")]
        speed: f64,
    },
    DownloadVoices,
    StopVoiceDownload,
    DeleteVoices,
    GetVoiceSample {
        voice: String,
    },
    SpeakText {
        text: String,
        #[serde(default)]
        voice: Option<String>,
        #[serde(default)]
        speed: Option<f64>,
        #[serde(default)]
        small: bool,
    },

    // --- Sessions, Workflow Steps, Review, Checks, Races, Groups, Guests, Slingshot ---
    ListSessions {
        #[serde(default)]
        include_archived: bool,
        #[serde(default)]
        archived_only: bool,
        #[serde(default)]
        limit: Option<u32>,
        #[serde(default)]
        offset: Option<u32>,
    },
    CreateSession {
        payload: serde_json::Value,
    },
    GetSession {
        id: String,
    },
    GetSessionContext {
        id: String,
    },
    ChangeSessionContext {
        id: String,
        action: String,
        revision: String,
    },
    UpdateSession {
        id: String,
        patch: serde_json::Value,
    },
    DeleteSession {
        id: String,
        #[serde(default)]
        undo: Option<bool>,
    },
    UndoDeleteSession {
        id: String,
    },
    SendSessionMessage {
        id: String,
        payload: serde_json::Value,
    },
    ForkSession {
        id: String,
        message_id: String,
    },
    RewindSession {
        id: String,
        message_id: String,
        last_id: String,
        #[serde(default)]
        files: bool,
    },
    UpdateSessionSteer {
        id: String,
        steer_id: String,
        payload: serde_json::Value,
    },
    PutBackStep {
        id: String,
        call_id: String,
    },
    MakeSessionProject {
        id: String,
    },
    SessionChanges {
        id: String,
        #[serde(default)]
        ignore_space: bool,
        #[serde(default)]
        scope: Option<String>,
    },
    GetSessionPage {
        id: String,
    },
    SessionFile {
        id: String,
        path: String,
    },
    DecideApproval {
        id: String,
        decision: String,
        #[serde(default)]
        hook_sha256: Option<String>,
    },
    AnswerQuestion {
        id: String,
        answer: String,
    },
    MarkSessionSeen {
        id: String,
        #[serde(default)]
        tests: Option<Vec<String>>,
    },
    SessionDo {
        id: String,
        payload: serde_json::Value,
    },
    DeliverMessage {
        id: String,
        request: serde_json::Value,
    },
    TriggerNextStep {
        id: String,
        action: String,
        #[serde(default)]
        payload: Option<serde_json::Value>,
    },
    GetSessionAgreed {
        id: String,
    },
    PatchSessionAgreed {
        id: String,
        patch: serde_json::Value,
    },
    CreateSessionComment {
        id: String,
        payload: serde_json::Value,
    },
    UpdateSessionComment {
        id: String,
        cid: String,
        body: String,
    },
    DeleteSessionComment {
        id: String,
        cid: String,
    },
    UndoSessionPart {
        id: String,
        payload: serde_json::Value,
    },
    IncludeSessionPart {
        id: String,
        payload: serde_json::Value,
    },
    MarkSessionFine {
        id: String,
        payload: serde_json::Value,
    },
    StartSessionReview {
        id: String,
        #[serde(default)]
        agent_id: Option<String>,
    },
    CancelSessionReview {
        id: String,
    },
    GetSessionAsked {
        id: String,
    },
    CheckSessionAsked {
        id: String,
    },
    StopSessionAsked {
        id: String,
    },
    SetSessionAskedFine {
        id: String,
        point_id: String,
        #[serde(default = "default_true")]
        fine: bool,
    },
    GetSessionChecks {
        id: String,
    },
    RunSessionChecks {
        id: String,
        #[serde(default)]
        payload: Option<serde_json::Value>,
    },
    StopSessionChecks {
        id: String,
    },
    GetSessionClash {
        id: String,
        #[serde(default)]
        with_session: Option<String>,
        #[serde(default)]
        repo: Option<String>,
    },
    FixSession {
        id: String,
        what: String,
    },
    LandSession {
        id: String,
        #[serde(default)]
        payload: Option<serde_json::Value>,
    },
    CancelLandSession {
        id: String,
    },
    CleanUpSession {
        id: String,
    },
    ResetSessionCare {
        id: String,
    },
    SideQuestion {
        id: String,
        question: String,
        #[serde(default)]
        retitle: bool,
    },
    GetSessionDictionary {
        id: String,
    },
    GetSessionSetup {
        id: String,
    },
    RetrySessionSetup {
        id: String,
        #[serde(default)]
        trust_hashes: Vec<String>,
    },
    SearchSessions {
        #[serde(default)]
        q: String,
        #[serde(default)]
        project: Option<String>,
        #[serde(default = "default_true")]
        include_archived: bool,
        #[serde(default)]
        limit: Option<u32>,
    },
    StartRace {
        payload: serde_json::Value,
    },
    GetRace {
        id: String,
    },
    PickRaceWinner {
        id: String,
        session_id: String,
    },
    RemoveRaceLoser {
        id: String,
        #[serde(default)]
        confirm: bool,
        #[serde(default)]
        session_id: Option<String>,
    },
    ProposeGroup {
        payload: serde_json::Value,
    },
    CreateGroup {
        payload: serde_json::Value,
    },
    ListGroups {
        #[serde(default)]
        project: Option<String>,
    },
    GetGroup {
        id: String,
    },
    UpdateGroup {
        id: String,
        patch: serde_json::Value,
    },
    StartGroup {
        id: String,
    },
    LandGroup {
        id: String,
    },
    ListGuests,
    CreateGuest {
        session_id: String,
        #[serde(default = "default_guest_ttl")]
        ttl: String,
        #[serde(default)]
        label: String,
    },
    RevokeGuest {
        id: String,
    },
    ReviewGuestSuggestion {
        session_id: String,
        sid: String,
        action: String,
    },
    SlingshotStart {
        payload: serde_json::Value,
    },
    SlingshotStop {
        ticket: String,
    },

    // --- Git, Multi-Repo, Pull Requests, Issues, Checkpoints, Projects, Actions, Running ---
    GetSessionGit {
        id: String,
        #[serde(default)]
        pull_request: bool,
    },
    GetGitIncoming {
        id: String,
    },
    PullGitIncoming {
        id: String,
        payload: serde_json::Value,
    },
    GitCommit {
        id: String,
        payload: serde_json::Value,
    },
    GitPush {
        id: String,
    },
    GitBringBack {
        id: String,
    },
    GitCreateBranch {
        id: String,
        name: String,
    },
    GitCreatePr {
        id: String,
        title: String,
        #[serde(default)]
        body: String,
        #[serde(default)]
        draft: bool,
    },
    GitDraft {
        id: String,
        kind: String,
    },
    GetSessionRestore {
        id: String,
        message_id: String,
    },
    RestoreSession {
        id: String,
        message_id: String,
    },
    GetSessionRequest {
        id: String,
    },
    ActOnSessionRequest {
        id: String,
        action: String,
        #[serde(default)]
        payload: serde_json::Value,
    },
    GitPushAll {
        id: String,
        #[serde(default)]
        payload: serde_json::Value,
    },
    GitOpenAllPrs {
        id: String,
        #[serde(default)]
        payload: serde_json::Value,
    },
    GitUndoMerge {
        id: String,
        payload: serde_json::Value,
    },
    Projects,
    GetProject {
        path: String,
    },
    UpdateProject {
        path: String,
        patch: serde_json::Value,
    },
    InitProject {
        path: String,
    },
    CloneProject {
        payload: serde_json::Value,
    },
    PublishProject {
        payload: serde_json::Value,
    },
    GetProjectIcon {
        path: String,
    },
    SetProjectIcon {
        path: String,
        image: String,
    },
    GetProjectMergeQueue {
        path: String,
        #[serde(default)]
        target: Option<String>,
    },
    MergeAllProject {
        payload: serde_json::Value,
    },
    CancelProjectMergeBatch {
        path: String,
        batch_id: String,
    },
    GetProjectPiece {
        path: String,
        id: String,
    },
    ListProjectCheckpoints {
        path: String,
    },
    SaveProjectCheckpoint {
        path: String,
        payload: serde_json::Value,
    },
    PreviewProjectCheckpoint {
        id: String,
        path: String,
        #[serde(default)]
        payload: serde_json::Value,
    },
    RestoreProjectCheckpoint {
        id: String,
        path: String,
        #[serde(default)]
        payload: serde_json::Value,
    },
    GetProjectDictionary {
        path: String,
    },
    GetProjectWhyLine {
        path: String,
        file: String,
        line: u32,
        #[serde(default)]
        session_id: Option<String>,
    },
    ListProjectRequests {
        path: String,
        #[serde(default)]
        view: Option<String>,
        #[serde(default)]
        page: Option<u32>,
    },
    OpenProjectRequest {
        path: String,
        number: u32,
        #[serde(default = "default_true")]
        own_copy: bool,
    },
    ListProjectIssues {
        path: String,
        #[serde(default)]
        tracker: Option<String>,
        #[serde(default)]
        q: Option<String>,
        #[serde(default)]
        state: Option<String>,
        #[serde(default)]
        page: Option<u32>,
    },
    CreateProjectIssue {
        payload: serde_json::Value,
    },
    UpdateProjectIssue {
        number: String,
        payload: serde_json::Value,
    },
    LinkIssuePr {
        number: String,
        payload: serde_json::Value,
    },
    ListProjectActions {
        path: String,
    },
    AddProjectAction {
        payload: serde_json::Value,
    },
    RunProjectAction {
        action_id: String,
        payload: serde_json::Value,
    },
    GetProjectSpace {
        path: String,
    },
    ClearProjectSpace {
        payload: serde_json::Value,
    },
    ListRunningPrograms,
    StopRunningProgram {
        payload: serde_json::Value,
    },

    // --- Files, Editor, Docs, Preview, Proof, Simulators, Decisions, Rules, Terminals ---
    ListFiles {
        #[serde(default)]
        session: Option<String>,
        #[serde(default)]
        project: Option<String>,
        #[serde(default)]
        path: Option<String>,
    },
    OpenFile {
        #[serde(default)]
        session: Option<String>,
        #[serde(default)]
        project: Option<String>,
        path: String,
        #[serde(default)]
        as_text: bool,
    },
    SaveFile {
        #[serde(default)]
        session: Option<String>,
        #[serde(default)]
        project: Option<String>,
        payload: serde_json::Value,
    },
    CreateFile {
        #[serde(default)]
        session: Option<String>,
        #[serde(default)]
        project: Option<String>,
        path: String,
        #[serde(default)]
        text: String,
        #[serde(default)]
        is_folder: bool,
    },
    RenameFile {
        #[serde(default)]
        session: Option<String>,
        #[serde(default)]
        project: Option<String>,
        path: String,
        to: String,
    },
    DeleteFile {
        #[serde(default)]
        session: Option<String>,
        #[serde(default)]
        project: Option<String>,
        path: String,
    },
    UndoFileDelete {
        undo: String,
        #[serde(default)]
        session: Option<String>,
        #[serde(default)]
        project: Option<String>,
    },
    ListDroppedLines {
        #[serde(default)]
        session: Option<String>,
        #[serde(default)]
        project: Option<String>,
    },
    RestoreDroppedLines {
        id: String,
        #[serde(default)]
        session: Option<String>,
        #[serde(default)]
        project: Option<String>,
    },
    DismissDroppedLines {
        id: String,
        #[serde(default)]
        session: Option<String>,
        #[serde(default)]
        project: Option<String>,
    },
    SearchFileNames {
        #[serde(default)]
        session: Option<String>,
        #[serde(default)]
        project: Option<String>,
        #[serde(default)]
        query: String,
        #[serde(default)]
        limit: Option<u32>,
    },
    SearchFileWords {
        #[serde(default)]
        session: Option<String>,
        #[serde(default)]
        project: Option<String>,
        query: String,
        #[serde(default)]
        case: bool,
        #[serde(default)]
        regex: bool,
        #[serde(default)]
        whole: bool,
        #[serde(default)]
        limit: Option<u32>,
    },
    GetRawFile {
        #[serde(default)]
        session: Option<String>,
        #[serde(default)]
        project: Option<String>,
        path: String,
    },
    GetFileTable {
        #[serde(default)]
        session: Option<String>,
        #[serde(default)]
        project: Option<String>,
        path: String,
        #[serde(default)]
        sheet: Option<String>,
        #[serde(default)]
        offset: Option<u32>,
        #[serde(default)]
        limit: Option<u32>,
    },
    GetFileArchive {
        #[serde(default)]
        session: Option<String>,
        #[serde(default)]
        project: Option<String>,
        path: String,
        #[serde(default)]
        offset: Option<u32>,
        #[serde(default)]
        limit: Option<u32>,
    },
    GetFileArchiveEntry {
        #[serde(default)]
        session: Option<String>,
        #[serde(default)]
        project: Option<String>,
        path: String,
        member: String,
    },
    GetPreview {
        id: String,
    },
    PostBrowserResult {
        id: String,
        payload: serde_json::Value,
    },
    ListSimulators,
    BootSimulator {
        udid: String,
        #[serde(default)]
        confirm_second: bool,
    },
    TapSimulator {
        udid: String,
        x: f64,
        y: f64,
        #[serde(default)]
        text: Option<String>,
    },
    UpdatePreviewSignIn {
        payload: serde_json::Value,
    },
    GetProof {
        id: String,
    },
    PostProof {
        id: String,
        payload: serde_json::Value,
    },
    GetProofArtifact {
        id: String,
        artifact_id: String,
    },
    ListDecisions,
    Rules,
    GetRule {
        id: String,
    },
    CreateRule {
        payload: serde_json::Value,
    },
    UpdateRule {
        id: String,
        payload: serde_json::Value,
    },
    DeleteRule {
        id: String,
        #[serde(default = "default_true")]
        confirm: bool,
        #[serde(default)]
        remove_file: bool,
    },
    PauseAllRules {
        paused: bool,
    },
    PreviewRule {
        sentence: String,
        project_path: Option<String>,
        zone: String,
    },
    EnableRule {
        id: String,
        enabled: bool,
        #[serde(default)]
        expected_hash: Option<String>,
    },
    RunRule {
        id: String,
    },
    GetRuleRuns {
        id: String,
        #[serde(default)]
        limit: Option<u32>,
        #[serde(default)]
        offset: Option<u32>,
    },
    DecideRuleStep {
        id: String,
        step_run_id: String,
        payload: serde_json::Value,
    },
    RotateRuleHook {
        id: String,
    },
    RuleSuggestions {
        #[serde(default)]
        path: Option<String>,
    },
    CreateRuleSuggestion {
        payload: serde_json::Value,
    },
    AcceptRuleSuggestion {
        id: String,
        payload: serde_json::Value,
    },
    SnoozeRuleSuggestion {
        id: String,
        #[serde(default)]
        days: Option<u32>,
    },
    NeverRuleSuggestion {
        id: String,
        #[serde(default)]
        reason: Option<String>,
    },
    DeleteRuleSuggestion {
        id: String,
    },
    ListTerminals {
        #[serde(default)]
        session_id: Option<String>,
    },
    CreateTerminal {
        session_id: String,
        #[serde(default)]
        title: Option<String>,
        #[serde(default = "default_cols")]
        cols: u16,
        #[serde(default = "default_rows")]
        rows: u16,
    },
    GetTerminalLog {
        id: String,
        #[serde(default)]
        tail_bytes: Option<u32>,
        #[serde(default)]
        as_text: bool,
    },
    GetTerminalExcerpt {
        id: String,
        #[serde(default)]
        text: Option<String>,
        #[serde(default)]
        lines: Option<u32>,
    },
    CloseTerminal {
        id: String,
        #[serde(default)]
        keep_log: bool,
    },
}

fn default_context_length() -> u32 {
    0
}
fn default_cols() -> u16 {
    100
}
fn default_rows() -> u16 {
    28
}
fn default_true() -> bool {
    true
}
fn default_voice_speed() -> f64 {
    1.0
}
fn default_guest_ttl() -> String {
    "day".to_string()
}

#[derive(Serialize)]
struct BootstrapFrame<'a> {
    version: u8,
    bearer: &'a str,
    app_secret: &'a str,
    nonce: &'a str,
}

#[derive(Deserialize)]
struct ReadyFrame {
    version: u8,
    ready: bool,
    port: u16,
    nonce: String,
}

struct ManagedProcess {
    #[cfg(windows)]
    job: OwnedHandle,
    #[cfg(windows)]
    process: OwnedHandle,
    #[cfg(not(windows))]
    process: std::sync::Mutex<std::process::Child>,
    stdin_pipe: Option<std::fs::File>,
}

impl ManagedProcess {
    #[cfg(windows)]
    fn is_alive(&self) -> bool {
        use windows_sys::Win32::Foundation::WAIT_TIMEOUT;
        use windows_sys::Win32::System::Threading::WaitForSingleObject;
        unsafe { WaitForSingleObject(self.process.as_raw_handle() as _, 0) == WAIT_TIMEOUT }
    }

    #[cfg(not(windows))]
    fn is_alive(&self) -> bool {
        self.process.lock().is_ok_and(|mut process| matches!(process.try_wait(), Ok(None)))
    }

    fn stop_gracefully(&mut self) {
        // Closing stdin notifies `--app-owned` to begin FastAPI lifespan shutdown.
        self.stdin_pipe.take();

        #[cfg(windows)]
        unsafe {
            use windows_sys::Win32::Foundation::WAIT_OBJECT_0;
            use windows_sys::Win32::System::JobObjects::TerminateJobObject;
            use windows_sys::Win32::System::Threading::WaitForSingleObject;

            let waited = WaitForSingleObject(self.process.as_raw_handle() as _, SHUTDOWN_GRACE_MS);
            if waited != WAIT_OBJECT_0 {
                let _ = TerminateJobObject(self.job.as_raw_handle() as _, 1);
                let _ = WaitForSingleObject(self.process.as_raw_handle() as _, 2_000);
            }
        }

        #[cfg(not(windows))]
        {
            let deadline = std::time::Instant::now() + Duration::from_millis(u64::from(SHUTDOWN_GRACE_MS));
            while self.is_alive() && std::time::Instant::now() < deadline {
                std::thread::sleep(Duration::from_millis(40));
            }
            if self.is_alive() {
                let mut process = self.process.lock().unwrap_or_else(std::sync::PoisonError::into_inner);
                // The helper leads its own group, so what it started goes with it.
                unsafe { libc::kill(-(process.id() as i32), libc::SIGKILL) };
                let _ = process.wait();
            }
        }
    }
}

impl Drop for ManagedProcess {
    fn drop(&mut self) {
        self.stop_gracefully();
    }
}

struct SupervisorInner {
    session: Option<PrivateServerSession>,
    next_generation: u64,
    last_error: Option<String>,
}

#[derive(Clone)]
pub struct ServerSupervisor {
    state: Arc<Mutex<SupervisorInner>>,
    http: reqwest::Client,
}

impl ServerSupervisor {
    pub fn new() -> Self {
        let http = reqwest::Client::builder()
            .no_proxy()
            .redirect(reqwest::redirect::Policy::none())
            .connect_timeout(Duration::from_secs(2))
            .timeout(Duration::from_secs(30))
            .build()
            .expect("failed to construct loopback reqwest client");

        Self {
            state: Arc::new(Mutex::new(SupervisorInner {
                session: None,
                next_generation: 1,
                last_error: None,
            })),
            http,
        }
    }

    pub async fn public_status(&self) -> PublicServerStatus {
        let mut guard = self.state.lock().await;
        let alive = guard
            .session
            .as_ref()
            .map(|s| s.process.is_alive())
            .unwrap_or(false);
        if !alive && guard.session.is_some() {
            guard.session = None;
            if guard.last_error.is_none() {
                guard.last_error = Some(HELPER_STOPPED.into());
            }
        }
        PublicServerStatus {
            online: alive,
            managed_by_app: alive,
            last_error: guard.last_error.clone(),
        }
    }

    pub async fn internal_auth_target(&self) -> Result<InternalAuthTarget, String> {
        let mut guard = self.state.lock().await;
        let Some(sess) = guard.session.as_ref() else {
            return Err(out_of_reach("it is not running"));
        };
        if !sess.process.is_alive() {
            guard.session = None;
            guard.last_error = Some(HELPER_STOPPED.into());
            return Err(out_of_reach("it has ended"));
        }
        Ok(InternalAuthTarget {
            port: sess.port,
            bearer: sess.bearer.clone(),
            app_secret: sess.app_secret.clone(),
            generation: sess.generation,
        })
    }

    pub async fn ensure_started(&self) -> PublicServerStatus {
        let mut guard = self.state.lock().await;

        if let Some(sess) = guard.session.as_ref() {
            if sess.process.is_alive() {
                return PublicServerStatus {
                    online: true,
                    managed_by_app: true,
                    last_error: None,
                };
            }
            guard.session = None;
        }

        let generation = guard.next_generation;
        guard.next_generation = guard.next_generation.saturating_add(1);

        // Spawn and authenticate our own managed helper process with creation-time Job containment.
        // Never attach to an unverified pre-existing localhost server.
        let launched = tokio::task::spawn_blocking(move || spawn_and_bootstrap(generation)).await;

        match launched {
            Ok(Ok(session)) => {
                guard.session = Some(session);
                guard.last_error = None;
                PublicServerStatus {
                    online: true,
                    managed_by_app: true,
                    last_error: None,
                }
            }
            failed => {
                let reason = failed.map_or_else(|problem| problem.to_string(), |launch| launch.err().unwrap_or_default());
                note(format_args!("The helper did not start: {reason}"));
                let words = if reason == HELPER_MISSING { HELPER_MISSING } else { HELPER_NOT_STARTED };
                guard.session = None;
                guard.last_error = Some(words.into());
                PublicServerStatus {
                    online: false,
                    managed_by_app: false,
                    last_error: guard.last_error.clone(),
                }
            }
        }
    }

    pub async fn execute_api(
        &self,
        call: ApiCall,
        sure_code: Option<String>,
    ) -> Result<serde_json::Value, String> {
        let target = self.internal_auth_target().await?;
        let spec = resolve_api_call(call)?;
        let url = format!("http://127.0.0.1:{}{}", target.port, spec.path);

        let wait = patience(&spec.method, &spec.path);
        let mut req = self.http.request(spec.method, &url).timeout(wait);
        if spec.needs_auth {
            req = req.header("Authorization", format!("Bearer {}", target.bearer.as_str()));
        }
        if spec.needs_app_secret {
            req = req.header("X-HG-Mac-App", target.app_secret.as_str());
        }
        // Says that this app asks a person first. Without it the helper does at once what it would ask about.
        // The other one asks for changed tests line by line, which the question then shows.
        req = req.header("X-Hypergravity-Sure", "1").header("X-Hypergravity-Test-Diff", "1");
        if let Some(code) = sure_code.filter(|c| !c.trim().is_empty()) {
            let safe_code = validate_identifier(code.trim(), "confirmation code")?;
            req = req.header("X-Hypergravity-Code", safe_code);
        }
        if let Some(payload) = spec.body {
            req = req.json(&payload);
        }
        if let Some(part) = spec.raw {
            req = req.header("Content-Type", "application/octet-stream").body(part);
        }

        let resp = req
            .send()
            .await
            .map_err(out_of_reach)?;
        let status = resp.status();
        let content_type = resp
            .headers()
            .get(reqwest::header::CONTENT_TYPE)
            .and_then(|v| v.to_str().ok())
            .unwrap_or("")
            .to_ascii_lowercase();

        let is_binary = !content_type.is_empty()
            && !content_type.contains("json")
            && !content_type.starts_with("text/");

        if status.is_success() && is_binary {
            let bytes = resp
                .bytes()
                .await
                .map_err(out_of_reach)?;
            if bytes.len() > MAX_BINARY_RESPONSE_BYTES {
                return Err("This file is too large to preview here.".into());
            }
            return Ok(serde_json::json!({
                "mime_type": content_type,
                "data_base64": STANDARD.encode(&bytes),
                "size_bytes": bytes.len(),
            }));
        }

        let text = resp
            .text()
            .await
            .map_err(out_of_reach)?;

        let parsed: serde_json::Value = if text.is_empty() {
            serde_json::Value::Null
        } else {
            serde_json::from_str(&text).unwrap_or_else(|_| serde_json::Value::String(text.clone()))
        };

        if !status.is_success() {
            let detail = parsed
                .get("detail")
                .and_then(|v| v.as_str())
                .map(ToOwned::to_owned)
                .unwrap_or_else(|| format!("Your computer couldn’t do that ({}).", status.as_u16()));
            return Err(serde_json::json!({
                "__hg_api_error__": true,
                "status": status.as_u16(),
                "detail": detail,
                "body": if parsed.is_object() { parsed } else { serde_json::Value::Null },
            })
            .to_string());
        }

        Ok(parsed)
    }

    pub fn shutdown_blocking(&self) {
        let mut guard = self.state.blocking_lock();
        if let Some(mut session) = guard.session.take() {
            session.process.stop_gracefully();
        }
    }
}

// The words of `Transport` in `Copy.swift`. What went wrong inside is for a developer, not for the screen.
const HELPER_MISSING: &str = "Hypergravity is missing a required component. Reinstall the app.";
const HELPER_STOPPED: &str = "The background service stopped.";
const HELPER_NOT_STARTED: &str = "The background service didn’t start. If it still doesn’t, restart your computer.";

/// For a developer who started the app in a terminal. `eprintln!` would end the task once that terminal is gone.
pub fn note(words: std::fmt::Arguments<'_>) {
    use std::io::Write as _;
    let _ = writeln!(std::io::stderr(), "{words}");
}

/// There was no answer from the helper, or only a part of it.
fn out_of_reach(reason: impl std::fmt::Display) -> String {
    note(format_args!("The helper did not answer: {reason}"));
    serde_json::json!({ "__hg_api_error__": true, "unreachable": true, "detail": "Couldn’t reach your computer." }).to_string()
}

pub fn validate_identifier(value: &str, label: &str) -> Result<String, String> {
    if value.is_empty() || value.len() > 128 {
        return Err(format!("Invalid {label}."));
    }
    if !value
        .bytes()
        .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'-' | b'_' | b'.' | b':'))
    {
        return Err(format!("Invalid characters in {label}."));
    }
    if value.contains("..") {
        return Err(format!("Invalid {label}."));
    }
    Ok(value.to_string())
}

fn validate_rel_path(value: &str, label: &str, allow_empty: bool) -> Result<String, String> {
    if !allow_empty && value.is_empty() {
        return Err(format!("Invalid {label}."));
    }
    if value.len() > 4096
        || value
            .bytes()
            .any(|b| b == 0 || b == b'\r' || b == b'\n' || b == b'\\' || b == b'#' || b == b'?')
    {
        return Err(format!("Invalid characters in {label}."));
    }
    for segment in value.split('/') {
        if segment == ".." {
            return Err(format!("Path traversal rejected in {label}."));
        }
    }
    Ok(value.to_string())
}

fn validate_query_str(value: &str, label: &str, max_len: usize) -> Result<String, String> {
    if value.len() > max_len || value.bytes().any(|b| b == 0 || b == b'\r' || b == b'\n') {
        return Err(format!("Invalid {label}."));
    }
    Ok(value.to_string())
}

fn validate_non_empty_query(value: &str, label: &str, max_len: usize) -> Result<String, String> {
    if value.trim().is_empty() {
        return Err(format!("Missing {label}."));
    }
    validate_query_str(value, label, max_len)
}

fn validate_sure_path(path: &str) -> Result<String, String> {
    if !path.starts_with("/api/")
        || path == "/api/sure"
        || path.len() > 4096
        || path.contains("..")
        || path
            .bytes()
            .any(|b| b < 0x20 || b == 0x7F || b == b'\\' || b == b'#' || b == b' ')
    {
        return Err("Invalid confirmation target path.".into());
    }
    Ok(path.to_string())
}

pub(crate) fn encode_query_component(value: &str) -> String {
    let mut out = String::with_capacity(value.len());
    for byte in value.bytes() {
        if byte.is_ascii_alphanumeric() || matches!(byte, b'-' | b'_' | b'.' | b'~') {
            out.push(byte as char);
        } else {
            out.push_str(&format!("%{:02X}", byte));
        }
    }
    out
}

fn build_query(base: &str, params: &[(&str, String)]) -> String {
    if params.is_empty() {
        return base.to_string();
    }
    let mut out = String::from(base);
    out.push('?');
    for (i, (k, v)) in params.iter().enumerate() {
        if i > 0 {
            out.push('&');
        }
        out.push_str(k);
        out.push('=');
        out.push_str(&encode_query_component(v));
    }
    out
}

fn place_query_params(
    session: Option<String>,
    project: Option<String>,
    allow_neither: bool,
) -> Result<Vec<(&'static str, String)>, String> {
    let s = session.filter(|v| !v.trim().is_empty());
    let p = project.filter(|v| !v.trim().is_empty());
    match (s, p) {
        (Some(sid), None) => Ok(vec![("session", validate_identifier(sid.trim(), "session id")?)]),
        (None, Some(proj)) => Ok(vec![(
            "project",
            validate_non_empty_query(proj.trim(), "project path", 4096)?,
        )]),
        (None, None) if allow_neither => Ok(vec![]),
        _ => Err("Specify either session or project, not both.".into()),
    }
}

/// How long an answer may take, in the same way as the Mac app. Git, installs and copies have hooks,
/// a network or a big disk to wait for, and giving up early would say "failed" while they go on.
fn patience(method: &reqwest::Method, path: &str) -> Duration {
    let path = path.split('?').next().unwrap_or(path);
    let changes = *method != reqwest::Method::GET;
    let ends = |tails: &[&str]| tails.iter().any(|tail| path.ends_with(tail));
    let seconds = match () {
        _ if changes && path == "/api/project/clone" => 1810,
        _ if changes && ends(&["/do", "/git/commit", "/land"]) => 900,
        _ if changes && ends(&["/git/bring-back"]) => 620,
        _ if changes && ends(&["/git/pull-request", "/pull-requests"]) => 400,
        _ if changes && path == "/api/cloud/bring" => 360,
        _ if changes && ends(&["/push-all", "/git/push", "/cloud/push"]) => 320,
        _ if changes && (path == "/api/sessions" || path.starts_with("/api/places/") || ends(&["/move", "/install", "/update"])) => 300,
        _ if path == "/api/tools/mcp-app/call" => 250,
        _ if changes && matches!(path, "/api/models/load" | "/api/cloud/start") => 240,
        _ if path == "/api/storage" => 180,
        _ if changes && (path.starts_with("/api/cloud/") || path.starts_with("/api/imports/") || path == "/api/permissions/folders") => 120,
        _ if changes && ends(&["/restore", "/rewind", "/undo-merge"]) => 120,
        _ if changes || path == "/api/project/piece" => 90,
        _ if path.starts_with("/api/sessions/") || matches!(path, "/api/diagnostics" | "/api/doctor") => 60,
        _ => 30,
    };
    Duration::from_secs(seconds)
}

struct ResolvedCall {
    method: reqwest::Method,
    path: String,
    body: Option<serde_json::Value>,
    /// A part of a file, as it is.
    raw: Option<Vec<u8>>,
    needs_auth: bool,
    needs_app_secret: bool,
}

impl ResolvedCall {
    fn auth(method: reqwest::Method, path: impl Into<String>, body: Option<serde_json::Value>) -> Self {
        Self {
            method,
            path: path.into(),
            body,
            raw: None,
            needs_auth: true,
            needs_app_secret: false,
        }
    }

    fn app_auth(method: reqwest::Method, path: impl Into<String>, body: Option<serde_json::Value>) -> Self {
        Self {
            method,
            path: path.into(),
            body,
            raw: None,
            needs_auth: true,
            needs_app_secret: true,
        }
    }

    fn public(method: reqwest::Method, path: impl Into<String>) -> Self {
        Self {
            method,
            path: path.into(),
            body: None,
            raw: None,
            needs_auth: false,
            needs_app_secret: false,
        }
    }
}

fn resolve_api_call(call: ApiCall) -> Result<ResolvedCall, String> {
    use reqwest::Method;

    match call {
        ApiCall::BeginGiven { name, size } => {
            if name.trim().is_empty() || name.chars().count() > 1024 {
                return Err("Invalid file name.".into());
            }
            Ok(ResolvedCall::auth(Method::POST, "/api/given", Some(serde_json::json!({ "name": name, "size": size }))))
        }
        ApiCall::AddGiven { id, at, data_base64 } => {
            let safe = validate_identifier(&id, "file id")?;
            let part = STANDARD.decode(data_base64.as_bytes()).map_err(|_| "Invalid part of a file.".to_string())?;
            if part.len() > MAX_GIVEN_PART_BYTES {
                return Err("This part of the file is too large.".into());
            }
            let mut call = ResolvedCall::auth(Method::PUT, format!("/api/given/{safe}?at={at}"), None);
            call.raw = Some(part);
            Ok(call)
        }
        ApiCall::DropGiven { id } => {
            let safe = validate_identifier(&id, "file id")?;
            Ok(ResolvedCall::auth(Method::DELETE, format!("/api/given/{safe}"), None))
        }

        // --- Core, Health, Doctor, Storage, Diagnostics, Updates, Overview, Glance, Widgets, Keys, Sure ---
        ApiCall::Health => Ok(ResolvedCall::public(Method::GET, "/health")),
        ApiCall::Status => Ok(ResolvedCall::auth(Method::GET, "/api/status", None)),
        ApiCall::GetDoctor => Ok(ResolvedCall::auth(Method::GET, "/api/doctor", None)),
        ApiCall::RepairDoctor { action, confirm } => {
            if !matches!(action.as_str(), "safe" | "processes") {
                return Err("Invalid doctor repair action.".into());
            }
            Ok(ResolvedCall::auth(
                Method::POST,
                "/api/doctor",
                Some(serde_json::json!({ "action": action, "confirm": confirm })),
            ))
        }
        ApiCall::GetStorage => Ok(ResolvedCall::auth(Method::GET, "/api/storage", None)),
        ApiCall::CompactStorage {
            kind,
            path,
            confirm,
        } => {
            if !matches!(kind.as_str(), "conversations" | "checkpoints" | "kept") {
                return Err("Invalid storage cleanup kind.".into());
            }
            let safe_path = match path {
                Some(p) if !p.trim().is_empty() => {
                    Some(validate_query_str(p.trim(), "project path", 4096)?)
                }
                _ => None,
            };
            Ok(ResolvedCall::auth(
                Method::POST,
                "/api/storage",
                Some(serde_json::json!({
                    "kind": kind,
                    "path": safe_path,
                    "confirm": confirm,
                })),
            ))
        }
        ApiCall::GetDiagnostics => Ok(ResolvedCall::auth(Method::GET, "/api/diagnostics", None)),
        ApiCall::GetUpdateActivity => {
            Ok(ResolvedCall::auth(Method::GET, "/api/updates/activity", None))
        }
        ApiCall::GetPending => Ok(ResolvedCall::auth(Method::GET, "/api/pending", None)),
        ApiCall::GetGlance => Ok(ResolvedCall::auth(Method::GET, "/api/glance", None)),
        ApiCall::ListWidgets => Ok(ResolvedCall::auth(Method::GET, "/api/widgets", None)),
        ApiCall::PutWidget { slot, payload } => {
            let safe = validate_identifier(&slot, "widget slot")?;
            Ok(ResolvedCall::auth(
                Method::PUT,
                format!("/api/widgets/{safe}"),
                Some(payload),
            ))
        }
        ApiCall::DeleteWidget { slot } => {
            let safe = validate_identifier(&slot, "widget slot")?;
            Ok(ResolvedCall::auth(
                Method::DELETE,
                format!("/api/widgets/{safe}"),
                None,
            ))
        }
        ApiCall::GetKeys => Ok(ResolvedCall::auth(Method::GET, "/api/keys", None)),
        ApiCall::UpdateKeys { payload } => {
            Ok(ResolvedCall::auth(Method::PUT, "/api/keys", Some(payload)))
        }
        ApiCall::ListSnippets => Ok(ResolvedCall::auth(Method::GET, "/api/snippets", None)),
        ApiCall::SaveSnippet { payload } => {
            Ok(ResolvedCall::auth(Method::POST, "/api/snippets", Some(payload)))
        }
        ApiCall::CheckSure { method, path, body } => {
            if !matches!(method.as_str(), "POST" | "PUT" | "PATCH" | "DELETE") {
                return Err("Invalid confirmation HTTP method.".into());
            }
            let safe_path = validate_sure_path(&path)?;
            Ok(ResolvedCall::auth(
                Method::POST,
                "/api/sure",
                Some(serde_json::json!({
                    "method": method,
                    "path": safe_path,
                    "body": body,
                })),
            ))
        }
        ApiCall::Workspaces { path } => {
            let route = match path {
                Some(p) if !p.trim().is_empty() => {
                    let safe = validate_query_str(p.trim(), "workspace path", 4096)?;
                    build_query("/api/workspaces", &[("path", safe)])
                }
                _ => "/api/workspaces".into(),
            };
            Ok(ResolvedCall::auth(Method::GET, route, None))
        }
        ApiCall::WorkspacesSuggested => {
            Ok(ResolvedCall::auth(Method::GET, "/api/workspaces/suggested", None))
        }
        ApiCall::WorkspacesStarters { path } => {
            let safe = validate_non_empty_query(path.trim(), "workspace path", 4096)?;
            Ok(ResolvedCall::auth(
                Method::GET,
                build_query("/api/workspaces/starters", &[("path", safe)]),
                None,
            ))
        }

        // --- Settings, Permissions, Pairing, Devices, Computer Use, Screen ---
        ApiCall::GetSettings => Ok(ResolvedCall::auth(Method::GET, "/api/settings", None)),
        ApiCall::UpdateSettings { patch } => {
            Ok(ResolvedCall::auth(Method::PATCH, "/api/settings", Some(patch)))
        }
        ApiCall::PairingPlaces => Ok(ResolvedCall::auth(Method::GET, "/api/pairing", None)),
        ApiCall::CreatePairing { kind, rights } => {
            let body = if kind.is_some() || rights.is_some() {
                let k = kind.unwrap_or_else(|| "phone".into());
                let r = rights.unwrap_or_else(|| "all".into());
                if !matches!(k.as_str(), "phone" | "mac") {
                    return Err("Invalid pairing kind.".into());
                }
                if !matches!(r.as_str(), "look" | "answer" | "all") {
                    return Err("Invalid pairing rights.".into());
                }
                Some(serde_json::json!({ "kind": k, "rights": r }))
            } else {
                None
            };
            Ok(ResolvedCall::auth(Method::POST, "/api/pairing", body))
        }
        ApiCall::CancelPairing => Ok(ResolvedCall::auth(Method::DELETE, "/api/pairing", None)),
        ApiCall::RotatePairing => Ok(ResolvedCall::auth(Method::POST, "/api/pairing/rotate", None)),
        ApiCall::Devices => Ok(ResolvedCall::auth(Method::GET, "/api/devices", None)),
        ApiCall::GetDeviceMe => Ok(ResolvedCall::auth(Method::GET, "/api/devices/me", None)),
        ApiCall::UpdateDevice { id, patch } => {
            let safe = validate_identifier(&id, "device id")?;
            Ok(ResolvedCall::auth(
                Method::PATCH,
                format!("/api/devices/{safe}"),
                Some(patch),
            ))
        }
        ApiCall::RevokeDevice { id } => {
            let safe = validate_identifier(&id, "device id")?;
            Ok(ResolvedCall::auth(
                Method::DELETE,
                format!("/api/devices/{safe}"),
                None,
            ))
        }
        ApiCall::StartLmStudio => Ok(ResolvedCall::auth(Method::POST, "/api/lmstudio/start", None)),
        ApiCall::GetPermissions => Ok(ResolvedCall::auth(Method::GET, "/api/permissions", None)),
        ApiCall::UpdatePermissions { states } => Ok(ResolvedCall::auth(
            Method::POST,
            "/api/permissions",
            Some(serde_json::json!({ "states": states })),
        )),
        ApiCall::GetPermissionFolders => {
            Ok(ResolvedCall::auth(Method::GET, "/api/permissions/folders", None))
        }
        ApiCall::CheckPermissionFolder { key } => {
            let safe = validate_identifier(&key, "folder key")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                "/api/permissions/folders",
                Some(serde_json::json!({ "key": safe })),
            ))
        }
        ApiCall::GetComputer { need } => {
            let route = match need.as_deref() {
                None => "/api/computer",
                Some("accessibility") => "/api/computer?need=accessibility",
                Some("screen") => "/api/computer?need=screen",
                Some(_) => return Err("Invalid computer permission name.".into()),
            };
            Ok(ResolvedCall::auth(Method::GET, route, None))
        }
        ApiCall::UpdateComputer { patch } => {
            Ok(ResolvedCall::auth(Method::PATCH, "/api/computer", Some(patch)))
        }
        ApiCall::RequestComputerPermission { ask } => {
            if !matches!(ask.as_str(), "accessibility" | "screen") {
                return Err("Invalid computer permission name.".into());
            }
            Ok(ResolvedCall::auth(
                Method::POST,
                "/api/computer/permissions",
                Some(serde_json::json!({ "ask": ask })),
            ))
        }
        ApiCall::ListComputerApps { search } => {
            let route = match search {
                Some(q) if !q.is_empty() => build_query(
                    "/api/computer/apps",
                    &[("search", validate_query_str(&q, "search query", 200)?)],
                ),
                _ => "/api/computer/apps".into(),
            };
            Ok(ResolvedCall::auth(Method::GET, route, None))
        }
        ApiCall::GetComputerActive { wait } => Ok(ResolvedCall::auth(
            Method::GET,
            if wait {
                "/api/computer/active?wait=true"
            } else {
                "/api/computer/active"
            },
            None,
        )),
        ApiCall::StopComputer => Ok(ResolvedCall::auth(Method::POST, "/api/computer/stop", None)),
        ApiCall::ListComputerGrants => {
            Ok(ResolvedCall::auth(Method::GET, "/api/computer/grants", None))
        }
        ApiCall::RevokeComputerGrant { payload } => Ok(ResolvedCall::auth(
            Method::POST,
            "/api/computer/revoke",
            Some(payload),
        )),
        ApiCall::ListComputerLearned => {
            Ok(ResolvedCall::auth(Method::GET, "/api/computer/learned", None))
        }
        ApiCall::DeleteComputerLearned { id } => {
            let safe = validate_identifier(&id, "learned item id")?;
            Ok(ResolvedCall::auth(
                Method::DELETE,
                format!("/api/computer/learned/{safe}"),
                None,
            ))
        }
        ApiCall::GetSessionComputer { id, last } => {
            let safe = validate_identifier(&id, "session id")?;
            let route = match last {
                Some(n) => format!("/api/sessions/{safe}/computer?last={}", n.min(2000)),
                None => format!("/api/sessions/{safe}/computer"),
            };
            Ok(ResolvedCall::auth(Method::GET, route, None))
        }
        ApiCall::UpdateSessionComputer { id, is_on, strict } => {
            let safe = validate_identifier(&id, "session id")?;
            Ok(ResolvedCall::auth(
                Method::PATCH,
                format!("/api/sessions/{safe}/computer"),
                Some(serde_json::json!({ "is_on": is_on, "strict": strict })),
            ))
        }
        ApiCall::FrontSessionComputer { id, app, live, strict } => {
            let safe = validate_identifier(&id, "session id")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/sessions/{safe}/computer/front"),
                Some(serde_json::json!({ "app": app, "live": live, "strict": strict })),
            ))
        }
        ApiCall::AllowSessionComputer { id, what, until } => {
            let safe = validate_identifier(&id, "session id")?;
            // The id of an app on Windows may be a path with backslashes or have an exclamation mark.
            if what.is_empty() || what.len() > 300 || what.contains(['/', '?', '#', '%']) || matches!(what.as_str(), "." | "..") {
                return Err("Invalid allowed target.".into());
            }
            let safe_what = encode_query_component(&what);
            if !matches!(until.as_str(), "session" | "project") {
                return Err("Invalid allow scope.".into());
            }
            Ok(ResolvedCall::auth(
                Method::PUT,
                format!("/api/sessions/{safe}/computer/allowed/{safe_what}"),
                Some(serde_json::json!({ "until": until })),
            ))
        }
        ApiCall::ForbidSessionComputer { id, what } => {
            let safe = validate_identifier(&id, "session id")?;
            let safe_what = validate_rel_path(&what, "forbidden target", false)?;
            let encoded = safe_what
                .split('/')
                .filter(|s| !s.is_empty())
                .map(encode_query_component)
                .collect::<Vec<_>>()
                .join("/");
            if encoded.is_empty() {
                return Err("Invalid forbidden target.".into());
            }
            Ok(ResolvedCall::auth(
                Method::DELETE,
                format!("/api/sessions/{safe}/computer/allowed/{encoded}"),
                None,
            ))
        }
        ApiCall::GetSessionComputerPicture { id, name } => {
            let safe = validate_identifier(&id, "session id")?;
            let route = match name {
                Some(name) => format!("/api/sessions/{safe}/computer/pictures/{}", validate_identifier(&name, "picture name")?),
                None => format!("/api/sessions/{safe}/computer/picture"),
            };
            Ok(ResolvedCall::auth(Method::GET, route, None))
        }
        ApiCall::ReportPresence { active, session_id, idle_seconds } => {
            let session_id = session_id.map(|id| validate_identifier(&id, "session id")).transpose()?;
            Ok(ResolvedCall::auth(
                Method::POST,
                "/api/presence",
                Some(serde_json::json!({ "active": active, "session_id": session_id, "idle_seconds": idle_seconds.max(0.0) })),
            ))
        }
        ApiCall::GetScreenCheck => Ok(ResolvedCall::auth(Method::GET, "/api/screen/check", None)),
        ApiCall::GetScreenStatus { device } => {
            let safe = validate_identifier(&device, "device id")?;
            Ok(ResolvedCall::auth(
                Method::GET,
                format!("/api/screen/{safe}"),
                None,
            ))
        }
        ApiCall::UpdateScreenGrant { device, mode } => {
            let safe = validate_identifier(&device, "device id")?;
            if !matches!(mode.as_str(), "off" | "see" | "control") {
                return Err("Invalid screen mode.".into());
            }
            Ok(ResolvedCall::auth(
                Method::PATCH,
                format!("/api/screen/{safe}"),
                Some(serde_json::json!({ "mode": mode })),
            ))
        }

        // --- Night Shift, Weekly Report, Workers (Usage & Plan Limits) ---
        ApiCall::GetNight => Ok(ResolvedCall::auth(Method::GET, "/api/night", None)),
        ApiCall::GetNightPlan => Ok(ResolvedCall::auth(Method::GET, "/api/night/plan", None)),
        ApiCall::AddNightTask { payload } => {
            Ok(ResolvedCall::auth(Method::POST, "/api/night/tasks", Some(payload)))
        }
        ApiCall::DeleteNightTask { id } => {
            let safe = validate_identifier(&id, "night task id")?;
            Ok(ResolvedCall::auth(
                Method::DELETE,
                format!("/api/night/tasks/{safe}"),
                None,
            ))
        }
        ApiCall::ReorderNightPlan { ids } => Ok(ResolvedCall::auth(
            Method::POST,
            "/api/night/plan/reorder",
            Some(serde_json::json!({ "ids": ids })),
        )),
        ApiCall::UpdateNightSettings { patch } => {
            Ok(ResolvedCall::auth(Method::PATCH, "/api/night/settings", Some(patch)))
        }
        ApiCall::StartNight { plan_hash } => {
            let safe = validate_identifier(&plan_hash, "plan hash")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                "/api/night/start",
                Some(serde_json::json!({ "plan_hash": safe })),
            ))
        }
        ApiCall::PauseNight => Ok(ResolvedCall::auth(Method::POST, "/api/night/pause", None)),
        ApiCall::StopNight => Ok(ResolvedCall::auth(Method::POST, "/api/night/stop", None)),
        ApiCall::GetNightReport { shift_id } => {
            let route = match shift_id {
                Some(sid) if !sid.trim().is_empty() => build_query(
                    "/api/night/report",
                    &[("shift_id", validate_identifier(sid.trim(), "shift id")?)],
                ),
                _ => "/api/night/report".into(),
            };
            Ok(ResolvedCall::auth(Method::GET, route, None))
        }
        ApiCall::MarkNightReportSeen { shift_id } => {
            let body = match shift_id {
                Some(sid) if !sid.trim().is_empty() => {
                    let safe = validate_identifier(sid.trim(), "shift id")?;
                    Some(serde_json::json!({ "shift_id": safe }))
                }
                _ => Some(serde_json::json!({})),
            };
            Ok(ResolvedCall::auth(Method::POST, "/api/night/report/seen", body))
        }
        ApiCall::GetWeek {
            days,
            path,
            project,
        } => {
            let mut params = Vec::new();
            if let Some(d) = days {
                params.push(("days", d.clamp(1, 365).to_string()));
            }
            if let Some(p) = path.filter(|v| !v.trim().is_empty()) {
                params.push(("path", validate_query_str(p.trim(), "path", 4096)?));
            }
            if let Some(p) = project.filter(|v| !v.trim().is_empty()) {
                params.push(("project", validate_query_str(p.trim(), "project", 4096)?));
            }
            Ok(ResolvedCall::auth(
                Method::GET,
                build_query("/api/week", &params),
                None,
            ))
        }
        ApiCall::GetWeekItems {
            metric,
            days,
            path,
            project,
            limit,
            offset,
        } => {
            let mut params = vec![("metric", validate_non_empty_query(&metric, "metric", 200)?)];
            if let Some(d) = days {
                params.push(("days", d.clamp(1, 365).to_string()));
            }
            if let Some(p) = path.filter(|v| !v.trim().is_empty()) {
                params.push(("path", validate_query_str(p.trim(), "path", 4096)?));
            }
            if let Some(p) = project.filter(|v| !v.trim().is_empty()) {
                params.push(("project", validate_query_str(p.trim(), "project", 4096)?));
            }
            if let Some(l) = limit {
                params.push(("limit", l.clamp(1, 200).to_string()));
            }
            if let Some(o) = offset {
                params.push(("offset", o.to_string()));
            }
            Ok(ResolvedCall::auth(
                Method::GET,
                build_query("/api/week/items", &params),
                None,
            ))
        }
        ApiCall::GetWorkers { path, days } => {
            let mut params = Vec::new();
            if let Some(p) = path.filter(|v| !v.trim().is_empty()) {
                params.push(("path", validate_query_str(p.trim(), "path", 4096)?));
            }
            if let Some(d) = days {
                params.push(("days", d.clamp(1, 365).to_string()));
            }
            Ok(ResolvedCall::auth(
                Method::GET,
                build_query("/api/workers", &params),
                None,
            ))
        }
        ApiCall::GetWorkerRuns {
            agent,
            path,
            days,
            limit,
            offset,
        } => {
            let mut params = Vec::new();
            if let Some(a) = agent.filter(|v| !v.trim().is_empty()) {
                params.push(("agent", validate_identifier(a.trim(), "agent id")?));
            }
            if let Some(p) = path.filter(|v| !v.trim().is_empty()) {
                params.push(("path", validate_query_str(p.trim(), "path", 4096)?));
            }
            if let Some(d) = days {
                params.push(("days", d.clamp(1, 365).to_string()));
            }
            if let Some(l) = limit {
                params.push(("limit", l.clamp(1, 200).to_string()));
            }
            if let Some(o) = offset {
                params.push(("offset", o.to_string()));
            }
            Ok(ResolvedCall::auth(
                Method::GET,
                build_query("/api/workers/runs", &params),
                None,
            ))
        }
        ApiCall::UpdateWorkerSettings { patch } => Ok(ResolvedCall::auth(
            Method::PATCH,
            "/api/workers/settings",
            Some(patch),
        )),

        // --- Models (Complete Local Model Store) ---
        ApiCall::Models { refresh } => Ok(ResolvedCall::auth(
            Method::GET,
            if refresh {
                "/api/models?again=true"
            } else {
                "/api/models"
            },
            None,
        )),
        ApiCall::LoadModel {
            model_id,
            context_length,
        } => {
            if model_id.trim().is_empty() || model_id.len() > 4096 {
                return Err("Invalid model_id.".into());
            }
            Ok(ResolvedCall::auth(
                Method::POST,
                "/api/models/load",
                Some(serde_json::json!({
                    "model_id": model_id,
                    "context_length": context_length,
                })),
            ))
        }
        ApiCall::UnloadModels => Ok(ResolvedCall::auth(Method::POST, "/api/models/unload", None)),
        ApiCall::GetModelsLoading => {
            Ok(ResolvedCall::auth(Method::GET, "/api/models/loading", None))
        }
        ApiCall::CancelModelLoad => {
            Ok(ResolvedCall::auth(Method::POST, "/api/models/load/cancel", None))
        }
        ApiCall::ReadyModel { payload } => {
            Ok(ResolvedCall::auth(Method::POST, "/api/models/ready", Some(payload)))
        }
        ApiCall::GetModelSettings => {
            Ok(ResolvedCall::auth(Method::GET, "/api/models/settings", None))
        }
        ApiCall::UpdateModelSettings { patch } => Ok(ResolvedCall::auth(
            Method::PATCH,
            "/api/models/settings",
            Some(patch),
        )),
        ApiCall::AddModelPlace { path } => {
            let safe = validate_non_empty_query(path.trim(), "model folder path", 4096)?;
            Ok(ResolvedCall::auth(
                Method::POST,
                "/api/models/places",
                Some(serde_json::json!({ "path": safe })),
            ))
        }
        ApiCall::RemoveModelPlace { path } => {
            let safe = validate_non_empty_query(path.trim(), "model folder path", 4096)?;
            Ok(ResolvedCall::auth(
                Method::DELETE,
                "/api/models/places",
                Some(serde_json::json!({ "path": safe })),
            ))
        }
        ApiCall::SuggestedModels => {
            Ok(ResolvedCall::auth(Method::GET, "/api/models/suggested", None))
        }
        ApiCall::SearchModels { q } => {
            let safe = validate_query_str(&q, "model search query", 500)?;
            Ok(ResolvedCall::auth(
                Method::GET,
                build_query("/api/models/search", &[("q", safe)]),
                None,
            ))
        }
        ApiCall::ListModelDownloads => {
            Ok(ResolvedCall::auth(Method::GET, "/api/models/downloads", None))
        }
        ApiCall::StartModelDownload { repo, variant } => {
            let safe_repo = validate_non_empty_query(repo.trim(), "model repo", 200)?;
            Ok(ResolvedCall::auth(
                Method::POST,
                "/api/models/downloads",
                Some(serde_json::json!({
                    "repo": safe_repo,
                    "variant": variant,
                })),
            ))
        }
        ApiCall::GetHelperModel { model_id } => {
            let safe = validate_non_empty_query(model_id.trim(), "model id", 4096)?;
            Ok(ResolvedCall::auth(
                Method::POST,
                "/api/models/helper",
                Some(serde_json::json!({ "model_id": safe })),
            ))
        }
        ApiCall::ControlModelDownload { id, action } => {
            let safe = validate_identifier(&id, "download id")?;
            if !matches!(action.as_str(), "pause" | "resume" | "cancel") {
                return Err("Invalid download action.".into());
            }
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/models/downloads/{safe}"),
                Some(serde_json::json!({ "do": action })),
            ))
        }
        ApiCall::TrashModel {
            model_id,
            confirmed,
        } => {
            let safe = validate_non_empty_query(model_id.trim(), "model id", 4096)?;
            Ok(ResolvedCall::auth(
                Method::POST,
                "/api/models/trash",
                Some(serde_json::json!({ "model_id": safe, "confirmed": confirmed })),
            ))
        }
        ApiCall::RevealModel { model_id } => {
            let safe = validate_non_empty_query(model_id.trim(), "model id", 4096)?;
            Ok(ResolvedCall::auth(
                Method::POST,
                "/api/models/reveal",
                Some(serde_json::json!({ "model_id": safe })),
            ))
        }

        // --- Agents, Accounts, ACP, Custom Endpoints, External MCP, Agent Updates ---
        ApiCall::Agents {
            again,
            in_view,
            installable,
            for_message,
        } => {
            let mut params = Vec::new();
            if again {
                params.push(("again", "true".into()));
            }
            if in_view {
                params.push(("in_view", "true".into()));
            }
            if installable {
                params.push(("installable", "true".into()));
            }
            if let Some(msg) = for_message.filter(|v| !v.is_empty()) {
                params.push(("for_message", validate_query_str(&msg, "for_message", 500)?));
            }
            Ok(ResolvedCall::auth(
                Method::GET,
                build_query("/api/agents", &params),
                None,
            ))
        }
        ApiCall::AddAgentAccount { kind, label } => {
            let safe_kind = validate_identifier(&kind, "agent kind")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                "/api/agents/accounts",
                Some(serde_json::json!({ "kind": safe_kind, "label": label })),
            ))
        }
        ApiCall::DeleteAgentAccount { id } => {
            let safe = validate_identifier(&id, "agent account id")?;
            Ok(ResolvedCall::auth(
                Method::DELETE,
                format!("/api/agents/accounts/{safe}"),
                None,
            ))
        }
        ApiCall::AddAcpAgent {
            name,
            command,
            args,
        } => Ok(ResolvedCall::auth(
            Method::POST,
            "/api/agents/acp",
            Some(serde_json::json!({
                "name": name,
                "command": command,
                "args": args,
            })),
        )),
        ApiCall::DeleteAcpAgent { id } => {
            let safe = validate_identifier(&id, "ACP agent id")?;
            Ok(ResolvedCall::auth(
                Method::DELETE,
                format!("/api/agents/acp/{safe}"),
                None,
            ))
        }
        ApiCall::CreateEndpoint { payload } => Ok(ResolvedCall::auth(
            Method::POST,
            "/api/agents/endpoints",
            Some(payload),
        )),
        ApiCall::UpdateEndpoint { id, patch } => {
            let safe = validate_identifier(&id, "endpoint id")?;
            Ok(ResolvedCall::auth(
                Method::PATCH,
                format!("/api/agents/endpoints/{safe}"),
                Some(patch),
            ))
        }
        ApiCall::DeleteEndpoint { id } => {
            let safe = validate_identifier(&id, "endpoint id")?;
            Ok(ResolvedCall::auth(
                Method::DELETE,
                format!("/api/agents/endpoints/{safe}"),
                None,
            ))
        }
        ApiCall::TestEndpoint { id } => {
            let safe = validate_identifier(&id, "endpoint id")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/agents/endpoints/{safe}/test"),
                None,
            ))
        }
        ApiCall::SignInAgent { id, on } => {
            let safe = validate_identifier(&id, "agent id")?;
            if !matches!(on.as_str(), "mac" | "phone") {
                return Err("Invalid sign-in target.".into());
            }
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/agents/{safe}/sign-in"),
                Some(serde_json::json!({ "on": on })),
            ))
        }
        ApiCall::SignOutAgent { id } => {
            let safe = validate_identifier(&id, "agent id")?;
            Ok(ResolvedCall::auth(
                Method::DELETE,
                format!("/api/agents/{safe}/sign-in"),
                None,
            ))
        }
        ApiCall::SignInAgentTerminal { id } => {
            let safe = validate_identifier(&id, "agent id")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/agents/{safe}/sign-in/terminal"),
                None,
            ))
        }
        ApiCall::GetAgentUpdate { id } => {
            let safe = validate_identifier(&id, "agent id")?;
            Ok(ResolvedCall::auth(
                Method::GET,
                format!("/api/agents/{safe}/update"),
                None,
            ))
        }
        ApiCall::UpdateAgent { id } => {
            let safe = validate_identifier(&id, "agent id")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/agents/{safe}/update"),
                None,
            ))
        }
        ApiCall::InstallAgent { id } => {
            let safe = validate_identifier(&id, "agent id")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/agents/{safe}/install"),
                None,
            ))
        }
        ApiCall::GetExternalMcp => Ok(ResolvedCall::auth(Method::GET, "/api/agents/mcp", None)),
        ApiCall::UpdateExternalMcp { enabled } => Ok(ResolvedCall::auth(
            Method::PATCH,
            "/api/agents/mcp",
            Some(serde_json::json!({ "enabled": enabled })),
        )),
        ApiCall::RotateExternalMcp => {
            Ok(ResolvedCall::auth(Method::POST, "/api/agents/mcp/rotate", None))
        }
        ApiCall::ResolveMcpRequest {
            id,
            decision,
            answer,
        } => {
            let safe = validate_identifier(&id, "MCP request id")?;
            if let Some(ref d) = decision {
                if !matches!(d.as_str(), "approve" | "reject") {
                    return Err("Invalid MCP request decision.".into());
                }
            }
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/agents/mcp/requests/{safe}"),
                Some(serde_json::json!({ "decision": decision, "answer": answer })),
            ))
        }

        // --- Tools, MCP Servers, Skills, Web Search, MCP Apps ---
        ApiCall::ListTools { project } => {
            let route = match project.filter(|v| !v.trim().is_empty()) {
                Some(p) => build_query(
                    "/api/tools",
                    &[("project", validate_query_str(p.trim(), "project path", 4096)?)],
                ),
                None => "/api/tools".into(),
            };
            Ok(ResolvedCall::auth(Method::GET, route, None))
        }
        ApiCall::UpdateWebTool { patch } => {
            Ok(ResolvedCall::auth(Method::PATCH, "/api/tools/web", Some(patch)))
        }
        ApiCall::SetWebToolSecret { payload } => Ok(ResolvedCall::auth(
            Method::POST,
            "/api/tools/web/secret",
            Some(payload),
        )),
        ApiCall::GetToolServer { id } => {
            let safe = validate_identifier(&id, "tool server id")?;
            Ok(ResolvedCall::auth(
                Method::GET,
                format!("/api/tools/servers/{safe}"),
                None,
            ))
        }
        ApiCall::CreateToolServer { payload } => Ok(ResolvedCall::auth(
            Method::POST,
            "/api/tools/servers",
            Some(payload),
        )),
        ApiCall::UpdateToolServer { id, patch } => {
            let safe = validate_identifier(&id, "tool server id")?;
            Ok(ResolvedCall::auth(
                Method::PATCH,
                format!("/api/tools/servers/{safe}"),
                Some(patch),
            ))
        }
        ApiCall::DeleteToolServer { id } => {
            let safe = validate_identifier(&id, "tool server id")?;
            Ok(ResolvedCall::auth(
                Method::DELETE,
                format!("/api/tools/servers/{safe}"),
                None,
            ))
        }
        ApiCall::StopToolServer { id } => {
            let safe = validate_identifier(&id, "tool server id")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/tools/servers/{safe}/stop"),
                None,
            ))
        }
        ApiCall::RetryToolServer { id } => {
            let safe = validate_identifier(&id, "tool server id")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/tools/servers/{safe}/retry"),
                None,
            ))
        }
        ApiCall::SetToolServerSecret { id, payload } => {
            let safe = validate_identifier(&id, "tool server id")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/tools/servers/{safe}/secret"),
                Some(payload),
            ))
        }
        ApiCall::StartToolServerSignIn { id } => {
            let safe = validate_identifier(&id, "tool server id")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/tools/servers/{safe}/sign-in"),
                None,
            ))
        }
        ApiCall::CancelToolServerSignIn { id } => {
            let safe = validate_identifier(&id, "tool server id")?;
            Ok(ResolvedCall::auth(
                Method::DELETE,
                format!("/api/tools/servers/{safe}/sign-in"),
                None,
            ))
        }
        ApiCall::GetSkill { id, project } => {
            let safe = validate_identifier(&id, "skill id")?;
            let route = match project.filter(|v| !v.trim().is_empty()) {
                Some(p) => build_query(
                    &format!("/api/tools/skills/{safe}"),
                    &[("project", validate_query_str(p.trim(), "project path", 4096)?)],
                ),
                None => format!("/api/tools/skills/{safe}"),
            };
            Ok(ResolvedCall::auth(Method::GET, route, None))
        }
        ApiCall::UpdateSkill { id, patch, project } => {
            let safe = validate_identifier(&id, "skill id")?;
            let route = match project.filter(|v| !v.trim().is_empty()) {
                Some(p) => build_query(
                    &format!("/api/tools/skills/{safe}"),
                    &[("project", validate_query_str(p.trim(), "project path", 4096)?)],
                ),
                None => format!("/api/tools/skills/{safe}"),
            };
            Ok(ResolvedCall::auth(Method::PATCH, route, Some(patch)))
        }
        ApiCall::AddSkillFolder { path } => {
            let safe = validate_non_empty_query(path.trim(), "skill folder path", 4096)?;
            Ok(ResolvedCall::auth(
                Method::POST,
                "/api/tools/skill-folders",
                Some(serde_json::json!({ "path": safe })),
            ))
        }
        ApiCall::RemoveSkillFolder { path } => {
            let safe = validate_non_empty_query(path.trim(), "skill folder path", 4096)?;
            Ok(ResolvedCall::auth(
                Method::DELETE,
                "/api/tools/skill-folders",
                Some(serde_json::json!({ "path": safe })),
            ))
        }
        ApiCall::RevealSkill { id } => {
            let safe = validate_identifier(&id, "skill id")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/tools/skills/{safe}/reveal"),
                None,
            ))
        }
        ApiCall::GetMcpApp {
            server,
            uri,
            session,
        } => {
            let mut params = vec![
                ("server", validate_non_empty_query(&server, "server", 200)?),
                ("uri", validate_non_empty_query(&uri, "uri", 2048)?),
            ];
            if let Some(sid) = session.filter(|v| !v.trim().is_empty()) {
                params.push(("session", validate_identifier(sid.trim(), "session id")?));
            }
            Ok(ResolvedCall::auth(
                Method::GET,
                build_query("/api/tools/mcp-app", &params),
                None,
            ))
        }
        ApiCall::CallMcpApp { payload } => Ok(ResolvedCall::auth(
            Method::POST,
            "/api/tools/mcp-app/call",
            Some(payload),
        )),

        // --- Environment Variables & Secrets ---
        ApiCall::GetEnv { session, project } => {
            let params = place_query_params(session, project, false)?;
            Ok(ResolvedCall::auth(
                Method::GET,
                build_query("/api/env", &params),
                None,
            ))
        }
        ApiCall::ShowEnvValue {
            session,
            project,
            path,
            name,
        } => {
            let params = place_query_params(session, project, false)?;
            Ok(ResolvedCall::auth(
                Method::POST,
                build_query("/api/env/show", &params),
                Some(serde_json::json!({ "path": path, "name": name })),
            ))
        }
        ApiCall::SaveEnv {
            session,
            project,
            payload,
        } => {
            let params = place_query_params(session, project, false)?;
            Ok(ResolvedCall::auth(
                Method::POST,
                build_query("/api/env/save", &params),
                Some(payload),
            ))
        }
        ApiCall::PasteEnv {
            session,
            project,
            path,
            text,
            replaces,
        } => {
            let params = place_query_params(session, project, false)?;
            Ok(ResolvedCall::auth(
                Method::POST,
                build_query("/api/env/paste", &params),
                Some(serde_json::json!({
                    "path": path,
                    "text": text,
                    "replaces": replaces,
                })),
            ))
        }
        ApiCall::MakeEnvFromExample {
            session,
            project,
            path,
        } => {
            let params = place_query_params(session, project, false)?;
            Ok(ResolvedCall::auth(
                Method::POST,
                build_query("/api/env/make", &params),
                Some(serde_json::json!({ "path": path })),
            ))
        }
        ApiCall::ListKeptEnv { session, project } => {
            let params = place_query_params(session, project, false)?;
            Ok(ResolvedCall::auth(
                Method::GET,
                build_query("/api/env/kept", &params),
                None,
            ))
        }
        ApiCall::RestoreKeptEnv {
            id,
            session,
            project,
            names,
        } => {
            let safe = validate_identifier(&id, "kept env id")?;
            let params = place_query_params(session, project, false)?;
            Ok(ResolvedCall::auth(
                Method::POST,
                build_query(&format!("/api/env/kept/{safe}/back"), &params),
                Some(serde_json::json!({ "names": names })),
            ))
        }
        ApiCall::AnswerSecret { id, value, refused } => {
            let safe = validate_identifier(&id, "secret request id")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/secrets/{safe}"),
                Some(serde_json::json!({ "value": value, "refused": refused })),
            ))
        }

        // --- Places, SSH, Tunnels, Session Moves, Cloud, Imports, Hosts/Trackers, Voices ---
        ApiCall::ListPlaces => Ok(ResolvedCall::auth(Method::GET, "/api/places", None)),
        ApiCall::GetPlace { id } => {
            let safe = validate_identifier(&id, "place id")?;
            Ok(ResolvedCall::auth(
                Method::GET,
                format!("/api/places/{safe}"),
                None,
            ))
        }
        ApiCall::AddMacPlace { uri } => Ok(ResolvedCall::auth(
            Method::POST,
            "/api/places/mac",
            Some(serde_json::json!({ "uri": uri })),
        )),
        ApiCall::AddSshPlace { host, name } => Ok(ResolvedCall::auth(
            Method::POST,
            "/api/places/ssh",
            Some(serde_json::json!({ "host": host, "name": name })),
        )),
        ApiCall::InstallPlaceHelper { id, payload } => {
            let safe = validate_identifier(&id, "place id")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/places/{safe}/install"),
                Some(if payload.is_null() {
                    serde_json::json!({})
                } else {
                    payload
                }),
            ))
        }
        ApiCall::RemovePlaceHelper { id, confirmed } => {
            let safe = validate_identifier(&id, "place id")?;
            let route = if confirmed {
                format!("/api/places/{safe}/helper?confirmed=true")
            } else {
                format!("/api/places/{safe}/helper")
            };
            Ok(ResolvedCall::auth(Method::DELETE, route, None))
        }
        ApiCall::RemovePlace { id } => {
            let safe = validate_identifier(&id, "place id")?;
            Ok(ResolvedCall::auth(
                Method::DELETE,
                format!("/api/places/{safe}"),
                None,
            ))
        }
        ApiCall::AddPlacePort {
            id,
            port,
            session_id,
        } => {
            let safe = validate_identifier(&id, "place id")?;
            let safe_sid = match session_id {
                Some(s) if !s.trim().is_empty() => {
                    Some(validate_identifier(s.trim(), "session id")?)
                }
                _ => None,
            };
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/places/{safe}/ports"),
                Some(serde_json::json!({ "port": port, "session_id": safe_sid })),
            ))
        }
        ApiCall::RemovePlacePort { id, tunnel_id } => {
            let safe = validate_identifier(&id, "place id")?;
            let safe_tid = validate_identifier(&tunnel_id, "tunnel id")?;
            Ok(ResolvedCall::auth(
                Method::DELETE,
                format!("/api/places/{safe}/ports/{safe_tid}"),
                None,
            ))
        }
        ApiCall::MoveSession { id, payload } => {
            let safe = validate_identifier(&id, "session id")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/sessions/{safe}/move"),
                Some(payload),
            ))
        }
        ApiCall::ReclaimSession { id, payload } => {
            let safe = validate_identifier(&id, "session id")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/sessions/{safe}/move/reclaim"),
                payload,
            ))
        }
        ApiCall::ListCloudFolders => {
            Ok(ResolvedCall::auth(Method::GET, "/api/cloud/folders", None))
        }
        ApiCall::ListCloudSessions { folder, inspect } => Ok(ResolvedCall::auth(
            Method::POST,
            "/api/cloud/list",
            Some(serde_json::json!({ "folder": folder, "inspect": inspect })),
        )),
        ApiCall::PushCloud { payload } => {
            Ok(ResolvedCall::auth(Method::POST, "/api/cloud/push", Some(payload)))
        }
        ApiCall::StartCloud { payload } => {
            Ok(ResolvedCall::auth(Method::POST, "/api/cloud/start", Some(payload)))
        }
        ApiCall::SendCloud { id, text } => {
            let safe = validate_identifier(&id, "cloud session id")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                "/api/cloud/send",
                Some(serde_json::json!({ "id": safe, "text": text })),
            ))
        }
        ApiCall::BringCloud { id, branch, commit } => {
            let safe = validate_identifier(&id, "cloud session id")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                "/api/cloud/bring",
                Some(serde_json::json!({ "id": safe, "branch": branch, "commit": commit })),
            ))
        }
        ApiCall::ListImports {
            q,
            source,
            offset,
            limit,
        } => {
            let mut params = Vec::new();
            if let Some(query) = q.filter(|v| !v.is_empty()) {
                params.push(("q", validate_query_str(&query, "import search query", 500)?));
            }
            if let Some(src) = source.filter(|v| !v.trim().is_empty()) {
                params.push(("source", validate_identifier(src.trim(), "import source")?));
            }
            if let Some(o) = offset {
                params.push(("offset", o.to_string()));
            }
            if let Some(l) = limit {
                params.push(("limit", l.clamp(1, 200).to_string()));
            }
            Ok(ResolvedCall::auth(
                Method::GET,
                build_query("/api/imports", &params),
                None,
            ))
        }
        ApiCall::ScanImports => Ok(ResolvedCall::auth(Method::POST, "/api/imports/scan", None)),
        ApiCall::ContinueImport { id, payload } => {
            let safe = validate_identifier(&id, "import id")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/imports/{safe}/continue"),
                payload,
            ))
        }
        ApiCall::ClearImportIndex => {
            Ok(ResolvedCall::auth(Method::DELETE, "/api/imports/index", None))
        }
        ApiCall::ListHosts => Ok(ResolvedCall::auth(Method::GET, "/api/hosts", None)),
        ApiCall::SignInHost { kind } => {
            let safe = validate_identifier(&kind, "host kind")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/hosts/{safe}/sign-in"),
                None,
            ))
        }
        ApiCall::CancelHostSignIn { kind } => {
            let safe = validate_identifier(&kind, "host kind")?;
            Ok(ResolvedCall::auth(
                Method::DELETE,
                format!("/api/hosts/{safe}/sign-in"),
                None,
            ))
        }
        ApiCall::SaveHostToken { kind, payload } => {
            let safe = validate_identifier(&kind, "host kind")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/hosts/{safe}/token"),
                Some(payload),
            ))
        }
        ApiCall::ListVoices => Ok(ResolvedCall::auth(Method::GET, "/api/voices", None)),
        ApiCall::SetVoiceChoice { voice, speed } => {
            if !speed.is_finite() {
                return Err("Invalid voice speed.".into());
            }
            Ok(ResolvedCall::auth(
                Method::PUT,
                "/api/voices/choice",
                Some(serde_json::json!({ "voice": voice, "speed": speed })),
            ))
        }
        ApiCall::DownloadVoices => {
            Ok(ResolvedCall::auth(Method::POST, "/api/voices/download", None))
        }
        ApiCall::StopVoiceDownload => {
            Ok(ResolvedCall::auth(Method::DELETE, "/api/voices/download", None))
        }
        ApiCall::DeleteVoices => Ok(ResolvedCall::auth(Method::DELETE, "/api/voices", None)),
        ApiCall::GetVoiceSample { voice } => {
            let safe = validate_identifier(&voice, "voice id")?;
            Ok(ResolvedCall::auth(
                Method::GET,
                format!("/api/voices/{safe}/sample"),
                None,
            ))
        }
        ApiCall::SpeakText {
            text,
            voice,
            speed,
            small,
        } => {
            if let Some(s) = speed {
                if !s.is_finite() {
                    return Err("Invalid voice speed.".into());
                }
            }
            Ok(ResolvedCall::auth(
                Method::POST,
                "/api/voices/speak",
                Some(serde_json::json!({
                    "text": text,
                    "voice": voice.unwrap_or_default(),
                    "speed": speed,
                    "small": small,
                })),
            ))
        }

        // --- Sessions, Workflow Steps, Review, Checks, Races, Groups, Guests, Slingshot ---
        ApiCall::ListSessions {
            include_archived,
            archived_only,
            limit,
            offset,
        } => {
            let mut params = Vec::new();
            if include_archived {
                params.push(("include_archived", "true".into()));
            }
            if archived_only {
                params.push(("archived_only", "true".into()));
            }
            if let Some(l) = limit {
                params.push(("limit", l.max(1).to_string()));
            }
            if let Some(o) = offset {
                params.push(("offset", o.to_string()));
            }
            Ok(ResolvedCall::auth(
                Method::GET,
                build_query("/api/sessions", &params),
                None,
            ))
        }
        ApiCall::CreateSession { payload } => {
            Ok(ResolvedCall::auth(Method::POST, "/api/sessions", Some(payload)))
        }
        ApiCall::GetSession { id } => {
            let safe = validate_identifier(&id, "session id")?;
            Ok(ResolvedCall::auth(
                Method::GET,
                format!("/api/sessions/{safe}"),
                None,
            ))
        }
        ApiCall::GetSessionContext { id } => {
            let safe = validate_identifier(&id, "session id")?;
            Ok(ResolvedCall::auth(
                Method::GET,
                format!("/api/sessions/{safe}/context"),
                None,
            ))
        }
        ApiCall::ChangeSessionContext { id, action, revision } => {
            let safe = validate_identifier(&id, "session id")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/sessions/{safe}/context"),
                Some(serde_json::json!({ "action": action, "revision": revision })),
            ))
        }
        ApiCall::UpdateSession { id, patch } => {
            let safe = validate_identifier(&id, "session id")?;
            Ok(ResolvedCall::auth(
                Method::PATCH,
                format!("/api/sessions/{safe}"),
                Some(patch),
            ))
        }
        ApiCall::DeleteSession { id, undo } => {
            let safe = validate_identifier(&id, "session id")?;
            let route = match undo {
                Some(true) => format!("/api/sessions/{safe}?undo=true"),
                Some(false) => format!("/api/sessions/{safe}?undo=false"),
                None => format!("/api/sessions/{safe}"),
            };
            Ok(ResolvedCall::auth(Method::DELETE, route, None))
        }
        ApiCall::UndoDeleteSession { id } => {
            let safe = validate_identifier(&id, "session id")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/sessions/{safe}/undo-delete"),
                None,
            ))
        }
        ApiCall::SendSessionMessage { id, payload } => {
            let safe = validate_identifier(&id, "session id")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/sessions/{safe}/messages"),
                Some(payload),
            ))
        }
        ApiCall::ForkSession { id, message_id } => {
            let safe = validate_identifier(&id, "session id")?;
            let safe_mid = validate_identifier(&message_id, "message id")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/sessions/{safe}/fork"),
                Some(serde_json::json!({ "message_id": safe_mid })),
            ))
        }
        ApiCall::RewindSession {
            id,
            message_id,
            last_id,
            files,
        } => {
            let safe = validate_identifier(&id, "session id")?;
            let safe_mid = validate_identifier(&message_id, "message id")?;
            let safe_last = validate_identifier(&last_id, "last message id")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/sessions/{safe}/rewind"),
                Some(serde_json::json!({
                    "message_id": safe_mid,
                    "last_id": safe_last,
                    "files": files,
                })),
            ))
        }
        ApiCall::UpdateSessionSteer {
            id,
            steer_id,
            payload,
        } => {
            let safe = validate_identifier(&id, "session id")?;
            let safe_steer = validate_identifier(&steer_id, "steer id")?;
            Ok(ResolvedCall::auth(
                Method::PATCH,
                format!("/api/sessions/{safe}/steers/{safe_steer}"),
                Some(payload),
            ))
        }
        ApiCall::PutBackStep { id, call_id } => {
            let safe = validate_identifier(&id, "session id")?;
            let safe_call = validate_identifier(&call_id, "tool call id")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/sessions/{safe}/steps/{safe_call}/put-back"),
                None,
            ))
        }
        ApiCall::MakeSessionProject { id } => {
            let safe = validate_identifier(&id, "session id")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/sessions/{safe}/project"),
                None,
            ))
        }
        ApiCall::SessionChanges {
            id,
            ignore_space,
            scope,
        } => {
            let safe = validate_identifier(&id, "session id")?;
            let mut params = Vec::new();
            if ignore_space {
                params.push(("ignore_space", "true".into()));
            }
            if let Some(sc) = scope.filter(|v| !v.trim().is_empty()) {
                params.push(("scope", validate_identifier(sc.trim(), "diff scope")?));
            }
            Ok(ResolvedCall::auth(
                Method::GET,
                build_query(&format!("/api/sessions/{safe}/changes"), &params),
                None,
            ))
        }
        ApiCall::GetSessionPage { id } => {
            let safe = validate_identifier(&id, "session id")?;
            Ok(ResolvedCall::auth(
                Method::GET,
                format!("/api/sessions/{safe}/page"),
                None,
            ))
        }
        ApiCall::SessionFile { id, path } => {
            let safe = validate_identifier(&id, "session id")?;
            let safe_path = validate_rel_path(&path, "file path", false)?;
            Ok(ResolvedCall::auth(
                Method::GET,
                build_query(&format!("/api/sessions/{safe}/file"), &[("path", safe_path)]),
                None,
            ))
        }
        ApiCall::DecideApproval {
            id,
            decision,
            hook_sha256,
        } => {
            let safe = validate_identifier(&id, "approval id")?;
            if !matches!(
                decision.as_str(),
                "approve" | "reject" | "approve_session" | "approve_always"
            ) {
                return Err("Invalid approval decision.".into());
            }
            let mut body = serde_json::json!({ "decision": decision });
            if let Some(hash) = hook_sha256.filter(|v| !v.is_empty()) {
                body["hook_sha256"] =
                    serde_json::Value::String(validate_identifier(&hash, "hook hash")?);
            }
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/approvals/{safe}"),
                Some(body),
            ))
        }
        ApiCall::AnswerQuestion { id, answer } => {
            let safe = validate_identifier(&id, "question id")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/questions/{safe}"),
                Some(serde_json::json!({ "answer": answer })),
            ))
        }
        ApiCall::MarkSessionSeen { id, tests } => {
            let safe = validate_identifier(&id, "session id")?;
            let body = tests.map(|t| serde_json::json!({ "tests": t }));
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/sessions/{safe}/seen"),
                body,
            ))
        }
        ApiCall::DeliverMessage { id, request } => {
            let safe = validate_identifier(&id, "session id")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/sessions/{safe}/outbox"),
                Some(request),
            ))
        }
        ApiCall::SessionDo { id, payload } => {
            let safe = validate_identifier(&id, "session id")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/sessions/{safe}/do"),
                Some(payload),
            ))
        }
        ApiCall::TriggerNextStep {
            id,
            action,
            payload,
        } => {
            let safe = validate_identifier(&id, "session id")?;
            if action.len() > 40 {
                return Err("Invalid session step action.".into());
            }
            let safe_action = validate_identifier(&action, "session action")?;
            let (route, body) = match safe_action.as_str() {
                "run_checks" => (
                    format!("/api/sessions/{safe}/checks"),
                    payload.unwrap_or_else(|| serde_json::json!({})),
                ),
                "land" | "merge" => (
                    format!("/api/sessions/{safe}/land"),
                    payload.unwrap_or_else(|| serde_json::json!({})),
                ),
                _ => {
                    let mut map = match payload {
                        Some(serde_json::Value::Object(m)) => m,
                        _ => serde_json::Map::new(),
                    };
                    map.insert("do".into(), serde_json::Value::String(safe_action));
                    (
                        format!("/api/sessions/{safe}/do"),
                        serde_json::Value::Object(map),
                    )
                }
            };
            Ok(ResolvedCall::auth(Method::POST, route, Some(body)))
        }
        ApiCall::GetSessionAgreed { id } => {
            let safe = validate_identifier(&id, "session id")?;
            Ok(ResolvedCall::auth(
                Method::GET,
                format!("/api/sessions/{safe}/agreed"),
                None,
            ))
        }
        ApiCall::PatchSessionAgreed { id, patch } => {
            let safe = validate_identifier(&id, "session id")?;
            Ok(ResolvedCall::auth(
                Method::PATCH,
                format!("/api/sessions/{safe}/agreed"),
                Some(patch),
            ))
        }
        ApiCall::CreateSessionComment { id, payload } => {
            let safe = validate_identifier(&id, "session id")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/sessions/{safe}/comments"),
                Some(payload),
            ))
        }
        ApiCall::UpdateSessionComment { id, cid, body } => {
            let safe = validate_identifier(&id, "session id")?;
            let safe_cid = validate_identifier(&cid, "comment id")?;
            Ok(ResolvedCall::auth(
                Method::PATCH,
                format!("/api/sessions/{safe}/comments/{safe_cid}"),
                Some(serde_json::json!({ "body": body })),
            ))
        }
        ApiCall::DeleteSessionComment { id, cid } => {
            let safe = validate_identifier(&id, "session id")?;
            let safe_cid = validate_identifier(&cid, "comment id")?;
            Ok(ResolvedCall::auth(
                Method::DELETE,
                format!("/api/sessions/{safe}/comments/{safe_cid}"),
                None,
            ))
        }
        ApiCall::UndoSessionPart { id, payload } => {
            let safe = validate_identifier(&id, "session id")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/sessions/{safe}/parts/undo"),
                Some(payload),
            ))
        }
        ApiCall::IncludeSessionPart { id, payload } => {
            let safe = validate_identifier(&id, "session id")?;
            Ok(ResolvedCall::auth(
                Method::PATCH,
                format!("/api/sessions/{safe}/parts/include"),
                Some(payload),
            ))
        }
        ApiCall::MarkSessionFine { id, payload } => {
            let safe = validate_identifier(&id, "session id")?;
            Ok(ResolvedCall::auth(
                Method::PUT,
                format!("/api/sessions/{safe}/fine"),
                Some(payload),
            ))
        }
        ApiCall::StartSessionReview { id, agent_id } => {
            let safe = validate_identifier(&id, "session id")?;
            let body = match agent_id.filter(|v| !v.trim().is_empty()) {
                Some(aid) => Some(serde_json::json!({
                    "agent_id": validate_identifier(aid.trim(), "agent id")?
                })),
                None => Some(serde_json::json!({})),
            };
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/sessions/{safe}/review"),
                body,
            ))
        }
        ApiCall::CancelSessionReview { id } => {
            let safe = validate_identifier(&id, "session id")?;
            Ok(ResolvedCall::auth(
                Method::DELETE,
                format!("/api/sessions/{safe}/review"),
                None,
            ))
        }
        ApiCall::GetSessionAsked { id } => {
            let safe = validate_identifier(&id, "session id")?;
            Ok(ResolvedCall::auth(
                Method::GET,
                format!("/api/sessions/{safe}/asked"),
                None,
            ))
        }
        ApiCall::CheckSessionAsked { id } => {
            let safe = validate_identifier(&id, "session id")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/sessions/{safe}/asked"),
                None,
            ))
        }
        ApiCall::StopSessionAsked { id } => {
            let safe = validate_identifier(&id, "session id")?;
            Ok(ResolvedCall::auth(
                Method::DELETE,
                format!("/api/sessions/{safe}/asked"),
                None,
            ))
        }
        ApiCall::SetSessionAskedFine { id, point_id, fine } => {
            let safe = validate_identifier(&id, "session id")?;
            let safe_pid = validate_identifier(&point_id, "point id")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/sessions/{safe}/asked/fine"),
                Some(serde_json::json!({ "point_id": safe_pid, "fine": fine })),
            ))
        }
        ApiCall::GetSessionChecks { id } => {
            let safe = validate_identifier(&id, "session id")?;
            Ok(ResolvedCall::auth(
                Method::GET,
                format!("/api/sessions/{safe}/checks"),
                None,
            ))
        }
        ApiCall::RunSessionChecks { id, payload } => {
            let safe = validate_identifier(&id, "session id")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/sessions/{safe}/checks"),
                Some(payload.unwrap_or_else(|| serde_json::json!({}))),
            ))
        }
        ApiCall::StopSessionChecks { id } => {
            let safe = validate_identifier(&id, "session id")?;
            Ok(ResolvedCall::auth(
                Method::DELETE,
                format!("/api/sessions/{safe}/checks"),
                None,
            ))
        }
        ApiCall::GetSessionClash {
            id,
            with_session,
            repo,
        } => {
            let safe = validate_identifier(&id, "session id")?;
            let mut params = Vec::new();
            if let Some(other) = with_session.filter(|v| !v.trim().is_empty()) {
                params.push(("with", validate_identifier(other.trim(), "other session id")?));
            }
            if let Some(r) = repo.filter(|v| !v.trim().is_empty()) {
                params.push(("repo", validate_identifier(r.trim(), "repo id")?));
            }
            Ok(ResolvedCall::auth(
                Method::GET,
                build_query(&format!("/api/sessions/{safe}/clash"), &params),
                None,
            ))
        }
        ApiCall::FixSession { id, what } => {
            let safe = validate_identifier(&id, "session id")?;
            if !matches!(what.as_str(), "checks" | "clash") {
                return Err("Invalid fix target.".into());
            }
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/sessions/{safe}/fix"),
                Some(serde_json::json!({ "what": what })),
            ))
        }
        ApiCall::LandSession { id, payload } => {
            let safe = validate_identifier(&id, "session id")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/sessions/{safe}/land"),
                Some(payload.unwrap_or_else(|| serde_json::json!({}))),
            ))
        }
        ApiCall::CancelLandSession { id } => {
            let safe = validate_identifier(&id, "session id")?;
            Ok(ResolvedCall::auth(
                Method::DELETE,
                format!("/api/sessions/{safe}/land"),
                None,
            ))
        }
        ApiCall::CleanUpSession { id } => {
            let safe = validate_identifier(&id, "session id")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/sessions/{safe}/clean-up"),
                None,
            ))
        }
        ApiCall::ResetSessionCare { id } => {
            let safe = validate_identifier(&id, "session id")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/sessions/{safe}/reset-care"),
                None,
            ))
        }
        ApiCall::SideQuestion {
            id,
            question,
            retitle,
        } => {
            let safe = validate_identifier(&id, "session id")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/sessions/{safe}/side"),
                Some(serde_json::json!({ "question": question, "retitle": retitle })),
            ))
        }
        ApiCall::GetSessionDictionary { id } => {
            let safe = validate_identifier(&id, "session id")?;
            Ok(ResolvedCall::auth(
                Method::GET,
                format!("/api/sessions/{safe}/dictionary"),
                None,
            ))
        }
        ApiCall::GetSessionSetup { id } => {
            let safe = validate_identifier(&id, "session id")?;
            Ok(ResolvedCall::auth(
                Method::GET,
                format!("/api/sessions/{safe}/setup"),
                None,
            ))
        }
        ApiCall::RetrySessionSetup { id, trust_hashes } => {
            let safe = validate_identifier(&id, "session id")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/sessions/{safe}/setup/retry"),
                Some(serde_json::json!({ "trust_hashes": trust_hashes })),
            ))
        }
        ApiCall::SearchSessions {
            q,
            project,
            include_archived,
            limit,
        } => {
            let mut params = vec![
                ("q", validate_query_str(&q, "search query", 500)?),
                (
                    "include_archived",
                    if include_archived { "true" } else { "false" }.into(),
                ),
            ];
            if let Some(p) = project.filter(|v| !v.trim().is_empty()) {
                params.push(("project", validate_query_str(p.trim(), "project path", 4096)?));
            }
            if let Some(l) = limit {
                params.push(("limit", l.clamp(1, 100).to_string()));
            }
            Ok(ResolvedCall::auth(
                Method::GET,
                build_query("/api/sessions/search", &params),
                None,
            ))
        }
        ApiCall::StartRace { payload } => {
            Ok(ResolvedCall::auth(Method::POST, "/api/races", Some(payload)))
        }
        ApiCall::GetRace { id } => {
            let safe = validate_identifier(&id, "race id")?;
            Ok(ResolvedCall::auth(
                Method::GET,
                format!("/api/races/{safe}"),
                None,
            ))
        }
        ApiCall::PickRaceWinner { id, session_id } => {
            let safe = validate_identifier(&id, "race id")?;
            let safe_sid = validate_identifier(&session_id, "session id")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/races/{safe}/keep"),
                Some(serde_json::json!({ "session_id": safe_sid })),
            ))
        }
        ApiCall::RemoveRaceLoser {
            id,
            confirm,
            session_id,
        } => {
            let safe = validate_identifier(&id, "race id")?;
            let safe_sid = match session_id.filter(|v| !v.trim().is_empty()) {
                Some(s) => Some(validate_identifier(s.trim(), "session id")?),
                None => None,
            };
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/races/{safe}/remove-loser"),
                Some(serde_json::json!({ "confirm": confirm, "session_id": safe_sid })),
            ))
        }
        ApiCall::ProposeGroup { payload } => Ok(ResolvedCall::auth(
            Method::POST,
            "/api/groups/propose",
            Some(payload),
        )),
        ApiCall::CreateGroup { payload } => {
            Ok(ResolvedCall::auth(Method::POST, "/api/groups", Some(payload)))
        }
        ApiCall::ListGroups { project } => {
            let route = match project.filter(|v| !v.trim().is_empty()) {
                Some(p) => build_query(
                    "/api/groups",
                    &[("project", validate_query_str(p.trim(), "project path", 4096)?)],
                ),
                None => "/api/groups".into(),
            };
            Ok(ResolvedCall::auth(Method::GET, route, None))
        }
        ApiCall::GetGroup { id } => {
            let safe = validate_identifier(&id, "group id")?;
            Ok(ResolvedCall::auth(
                Method::GET,
                format!("/api/groups/{safe}"),
                None,
            ))
        }
        ApiCall::UpdateGroup { id, patch } => {
            let safe = validate_identifier(&id, "group id")?;
            Ok(ResolvedCall::auth(
                Method::PATCH,
                format!("/api/groups/{safe}"),
                Some(patch),
            ))
        }
        ApiCall::StartGroup { id } => {
            let safe = validate_identifier(&id, "group id")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/groups/{safe}/start"),
                None,
            ))
        }
        ApiCall::LandGroup { id } => {
            let safe = validate_identifier(&id, "group id")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/groups/{safe}/land"),
                None,
            ))
        }
        ApiCall::ListGuests => Ok(ResolvedCall::auth(Method::GET, "/api/guests", None)),
        ApiCall::CreateGuest {
            session_id,
            ttl,
            label,
        } => {
            let safe_sid = validate_identifier(&session_id, "session id")?;
            if !matches!(ttl.as_str(), "day" | "week") {
                return Err("Invalid guest link TTL.".into());
            }
            Ok(ResolvedCall::auth(
                Method::POST,
                "/api/guests",
                Some(serde_json::json!({
                    "session_id": safe_sid,
                    "ttl": ttl,
                    "label": label,
                })),
            ))
        }
        ApiCall::RevokeGuest { id } => {
            let safe = validate_identifier(&id, "guest id")?;
            Ok(ResolvedCall::auth(
                Method::DELETE,
                format!("/api/guests/{safe}"),
                None,
            ))
        }
        ApiCall::ReviewGuestSuggestion {
            session_id,
            sid,
            action,
        } => {
            let safe_session = validate_identifier(&session_id, "session id")?;
            let safe_sid = validate_identifier(&sid, "suggestion id")?;
            if !matches!(action.as_str(), "accept" | "dismiss") {
                return Err("Invalid guest suggestion action.".into());
            }
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/sessions/{safe_session}/suggestions/{safe_sid}"),
                Some(serde_json::json!({ "action": action })),
            ))
        }
        ApiCall::SlingshotStart { payload } => {
            Ok(ResolvedCall::auth(Method::POST, "/api/slingshot", Some(payload)))
        }
        ApiCall::SlingshotStop { ticket } => {
            let safe = validate_identifier(&ticket, "slingshot ticket")?;
            Ok(ResolvedCall::auth(
                Method::DELETE,
                format!("/api/slingshot/{safe}"),
                None,
            ))
        }

        // --- Git, Multi-Repo, Pull Requests, Issues, Checkpoints, Projects, Actions, Running ---
        ApiCall::GetSessionGit { id, pull_request } => {
            let safe = validate_identifier(&id, "session id")?;
            let route = if pull_request {
                format!("/api/sessions/{safe}/git?pull_request=true")
            } else {
                format!("/api/sessions/{safe}/git")
            };
            Ok(ResolvedCall::auth(Method::GET, route, None))
        }
        ApiCall::GetGitIncoming { id } => {
            let safe = validate_identifier(&id, "session id")?;
            Ok(ResolvedCall::auth(
                Method::GET,
                format!("/api/sessions/{safe}/git/incoming"),
                None,
            ))
        }
        ApiCall::PullGitIncoming { id, payload } => {
            let safe = validate_identifier(&id, "session id")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/sessions/{safe}/git/incoming"),
                Some(payload),
            ))
        }
        ApiCall::GitCommit { id, payload } => {
            let safe = validate_identifier(&id, "session id")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/sessions/{safe}/git/commit"),
                Some(payload),
            ))
        }
        ApiCall::GitPush { id } => {
            let safe = validate_identifier(&id, "session id")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/sessions/{safe}/git/push"),
                None,
            ))
        }
        ApiCall::GitBringBack { id } => {
            let safe = validate_identifier(&id, "session id")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/sessions/{safe}/git/bring-back"),
                None,
            ))
        }
        ApiCall::GitCreateBranch { id, name } => {
            let safe = validate_identifier(&id, "session id")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/sessions/{safe}/git/branch"),
                Some(serde_json::json!({ "name": name })),
            ))
        }
        ApiCall::GitCreatePr {
            id,
            title,
            body,
            draft,
        } => {
            let safe = validate_identifier(&id, "session id")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/sessions/{safe}/git/pull-request"),
                Some(serde_json::json!({
                    "title": title,
                    "body": body,
                    "draft": draft,
                })),
            ))
        }
        ApiCall::GitDraft { id, kind } => {
            let safe = validate_identifier(&id, "session id")?;
            let safe_kind = validate_identifier(&kind, "draft kind")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/sessions/{safe}/git/draft"),
                Some(serde_json::json!({ "kind": safe_kind })),
            ))
        }
        ApiCall::GetSessionRestore { id, message_id } => {
            let safe = validate_identifier(&id, "session id")?;
            let safe_mid = validate_identifier(&message_id, "message id")?;
            Ok(ResolvedCall::auth(
                Method::GET,
                build_query(
                    &format!("/api/sessions/{safe}/restore"),
                    &[("message_id", safe_mid)],
                ),
                None,
            ))
        }
        ApiCall::RestoreSession { id, message_id } => {
            let safe = validate_identifier(&id, "session id")?;
            let safe_mid = validate_identifier(&message_id, "message id")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/sessions/{safe}/restore"),
                Some(serde_json::json!({ "message_id": safe_mid })),
            ))
        }
        ApiCall::GetSessionRequest { id } => {
            let safe = validate_identifier(&id, "session id")?;
            Ok(ResolvedCall::auth(
                Method::GET,
                format!("/api/sessions/{safe}/request"),
                None,
            ))
        }
        ApiCall::ActOnSessionRequest {
            id,
            action,
            payload,
        } => {
            let safe = validate_identifier(&id, "session id")?;
            let safe_action = validate_identifier(&action, "request action")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/sessions/{safe}/request/{safe_action}"),
                Some(if payload.is_null() {
                    serde_json::json!({})
                } else {
                    payload
                }),
            ))
        }
        ApiCall::GitPushAll { id, payload } => {
            let safe = validate_identifier(&id, "session id")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/sessions/{safe}/push-all"),
                Some(if payload.is_null() {
                    serde_json::json!({})
                } else {
                    payload
                }),
            ))
        }
        ApiCall::GitOpenAllPrs { id, payload } => {
            let safe = validate_identifier(&id, "session id")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/sessions/{safe}/pull-requests"),
                Some(if payload.is_null() {
                    serde_json::json!({})
                } else {
                    payload
                }),
            ))
        }
        ApiCall::GitUndoMerge { id, payload } => {
            let safe = validate_identifier(&id, "session id")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/sessions/{safe}/undo-merge"),
                Some(payload),
            ))
        }
        ApiCall::Projects => Ok(ResolvedCall::auth(Method::GET, "/api/projects", None)),
        ApiCall::GetProject { path } => {
            let safe = validate_non_empty_query(path.trim(), "project path", 4096)?;
            Ok(ResolvedCall::auth(
                Method::GET,
                build_query("/api/project", &[("path", safe)]),
                None,
            ))
        }
        ApiCall::UpdateProject { path, patch } => {
            let safe = validate_non_empty_query(path.trim(), "project path", 4096)?;
            Ok(ResolvedCall::auth(
                Method::PATCH,
                build_query("/api/project", &[("path", safe)]),
                Some(patch),
            ))
        }
        ApiCall::InitProject { path } => {
            let safe = validate_non_empty_query(path.trim(), "project path", 4096)?;
            Ok(ResolvedCall::auth(
                Method::POST,
                build_query("/api/project/init", &[("path", safe)]),
                None,
            ))
        }
        ApiCall::CloneProject { payload } => Ok(ResolvedCall::auth(
            Method::POST,
            "/api/project/clone",
            Some(payload),
        )),
        ApiCall::PublishProject { payload } => Ok(ResolvedCall::auth(
            Method::POST,
            "/api/project/publish",
            Some(payload),
        )),
        ApiCall::GetProjectIcon { path } => {
            let safe = validate_non_empty_query(path.trim(), "project path", 4096)?;
            Ok(ResolvedCall::auth(
                Method::GET,
                build_query("/api/project/icon", &[("path", safe)]),
                None,
            ))
        }
        ApiCall::SetProjectIcon { path, image } => {
            let safe = validate_non_empty_query(path.trim(), "project path", 4096)?;
            Ok(ResolvedCall::auth(
                Method::POST,
                build_query("/api/project/icon", &[("path", safe)]),
                Some(serde_json::json!({ "image": image })),
            ))
        }
        ApiCall::GetProjectMergeQueue { path, target } => {
            let mut params = vec![("path", validate_non_empty_query(path.trim(), "project path", 4096)?)];
            if let Some(t) = target.filter(|v| !v.trim().is_empty()) {
                params.push(("target", validate_query_str(t.trim(), "target branch", 256)?));
            }
            Ok(ResolvedCall::auth(
                Method::GET,
                build_query("/api/project/merge-all", &params),
                None,
            ))
        }
        ApiCall::MergeAllProject { payload } => Ok(ResolvedCall::auth(
            Method::POST,
            "/api/project/merge-all",
            Some(payload),
        )),
        ApiCall::CancelProjectMergeBatch { path, batch_id } => {
            let safe_path = validate_non_empty_query(path.trim(), "project path", 4096)?;
            let safe_bid = validate_identifier(&batch_id, "batch id")?;
            Ok(ResolvedCall::auth(
                Method::DELETE,
                build_query(
                    "/api/project/merge-all",
                    &[("path", safe_path), ("batch_id", safe_bid)],
                ),
                None,
            ))
        }
        ApiCall::GetProjectPiece { path, id } => {
            let safe_path = validate_non_empty_query(path.trim(), "project path", 4096)?;
            let safe_id = validate_query_str(&id, "piece id", 4096)?;
            Ok(ResolvedCall::auth(
                Method::GET,
                build_query("/api/project/piece", &[("path", safe_path), ("id", safe_id)]),
                None,
            ))
        }
        ApiCall::ListProjectCheckpoints { path } => {
            let safe = validate_non_empty_query(path.trim(), "project path", 4096)?;
            Ok(ResolvedCall::auth(
                Method::GET,
                build_query("/api/project/checkpoints", &[("path", safe)]),
                None,
            ))
        }
        ApiCall::SaveProjectCheckpoint { path, payload } => {
            let safe = validate_non_empty_query(path.trim(), "project path", 4096)?;
            Ok(ResolvedCall::auth(
                Method::POST,
                build_query("/api/project/checkpoints", &[("path", safe)]),
                Some(payload),
            ))
        }
        ApiCall::PreviewProjectCheckpoint { id, path, payload } => {
            let safe_id = validate_identifier(&id, "checkpoint id")?;
            let safe_path = validate_non_empty_query(path.trim(), "project path", 4096)?;
            Ok(ResolvedCall::auth(
                Method::POST,
                build_query(
                    &format!("/api/project/checkpoints/{safe_id}/preview"),
                    &[("path", safe_path)],
                ),
                Some(if payload.is_null() {
                    serde_json::json!({})
                } else {
                    payload
                }),
            ))
        }
        ApiCall::RestoreProjectCheckpoint { id, path, payload } => {
            let safe_id = validate_identifier(&id, "checkpoint id")?;
            let safe_path = validate_non_empty_query(path.trim(), "project path", 4096)?;
            Ok(ResolvedCall::auth(
                Method::POST,
                build_query(
                    &format!("/api/project/checkpoints/{safe_id}/restore"),
                    &[("path", safe_path)],
                ),
                Some(if payload.is_null() {
                    serde_json::json!({})
                } else {
                    payload
                }),
            ))
        }
        ApiCall::GetProjectDictionary { path } => {
            let safe = validate_non_empty_query(path.trim(), "project path", 4096)?;
            Ok(ResolvedCall::auth(
                Method::GET,
                build_query("/api/projects/dictionary", &[("path", safe)]),
                None,
            ))
        }
        ApiCall::GetProjectWhyLine {
            path,
            file,
            line,
            session_id,
        } => {
            let mut params = vec![
                ("path", validate_non_empty_query(path.trim(), "project path", 4096)?),
                ("file", validate_rel_path(&file, "file path", false)?),
                ("line", line.max(1).to_string()),
            ];
            if let Some(sid) = session_id.filter(|v| !v.trim().is_empty()) {
                params.push(("session_id", validate_identifier(sid.trim(), "session id")?));
            }
            Ok(ResolvedCall::auth(
                Method::GET,
                build_query("/api/project/why-line", &params),
                None,
            ))
        }
        ApiCall::ListProjectRequests { path, view, page } => {
            let mut params = vec![("path", validate_non_empty_query(path.trim(), "project path", 4096)?)];
            if let Some(v) = view.filter(|x| !x.trim().is_empty()) {
                params.push(("view", validate_identifier(v.trim(), "request view")?));
            }
            if let Some(p) = page {
                params.push(("page", p.max(1).to_string()));
            }
            Ok(ResolvedCall::auth(
                Method::GET,
                build_query("/api/project/requests", &params),
                None,
            ))
        }
        ApiCall::OpenProjectRequest {
            path,
            number,
            own_copy,
        } => Ok(ResolvedCall::auth(
            Method::POST,
            "/api/requests/open",
            Some(serde_json::json!({
                "path": path,
                "number": number,
                "own_copy": own_copy,
            })),
        )),
        ApiCall::ListProjectIssues {
            path,
            tracker,
            q,
            state,
            page,
        } => {
            let mut params = vec![("path", validate_non_empty_query(path.trim(), "project path", 4096)?)];
            if let Some(t) = tracker.filter(|v| !v.trim().is_empty()) {
                params.push(("tracker", validate_identifier(t.trim(), "tracker")?));
            }
            if let Some(query) = q.filter(|v| !v.is_empty()) {
                params.push(("q", validate_query_str(&query, "issue search", 500)?));
            }
            if let Some(st) = state.filter(|v| !v.trim().is_empty()) {
                params.push(("state", validate_identifier(st.trim(), "issue state")?));
            }
            if let Some(p) = page {
                params.push(("page", p.max(1).to_string()));
            }
            Ok(ResolvedCall::auth(
                Method::GET,
                build_query("/api/project/issues", &params),
                None,
            ))
        }
        ApiCall::CreateProjectIssue { payload } => Ok(ResolvedCall::auth(
            Method::POST,
            "/api/project/issues",
            Some(payload),
        )),
        ApiCall::UpdateProjectIssue { number, payload } => {
            let safe = validate_identifier(&number, "issue number")?;
            Ok(ResolvedCall::auth(
                Method::PATCH,
                format!("/api/project/issues/{safe}"),
                Some(payload),
            ))
        }
        ApiCall::LinkIssuePr { number, payload } => {
            let safe = validate_identifier(&number, "issue number")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/project/issues/{safe}/link-pr"),
                Some(payload),
            ))
        }
        ApiCall::ListProjectActions { path } => {
            let safe = validate_non_empty_query(path.trim(), "project path", 4096)?;
            Ok(ResolvedCall::auth(
                Method::GET,
                build_query("/api/project/actions", &[("path", safe)]),
                None,
            ))
        }
        ApiCall::AddProjectAction { payload } => Ok(ResolvedCall::auth(
            Method::POST,
            "/api/project/actions",
            Some(payload),
        )),
        ApiCall::RunProjectAction { action_id, payload } => {
            let safe = validate_identifier(&action_id, "action id")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/project/actions/{safe}/run"),
                Some(payload),
            ))
        }
        ApiCall::GetProjectSpace { path } => {
            let safe = validate_non_empty_query(path.trim(), "project path", 4096)?;
            Ok(ResolvedCall::auth(
                Method::GET,
                build_query("/api/project/space", &[("path", safe)]),
                None,
            ))
        }
        ApiCall::ClearProjectSpace { payload } => Ok(ResolvedCall::auth(
            Method::POST,
            "/api/project/space/clear",
            Some(payload),
        )),
        ApiCall::ListRunningPrograms => Ok(ResolvedCall::auth(Method::GET, "/api/running", None)),
        ApiCall::StopRunningProgram { payload } => Ok(ResolvedCall::auth(
            Method::POST,
            "/api/running/stop",
            Some(payload),
        )),

        // --- Files, Editor, Docs, Preview, Proof, Simulators, Decisions, Rules, Terminals ---
        ApiCall::ListFiles {
            session,
            project,
            path,
        } => {
            let mut params = place_query_params(session, project, false)?;
            if let Some(p) = path.filter(|v| !v.is_empty()) {
                params.push(("path", validate_rel_path(&p, "folder path", true)?));
            }
            Ok(ResolvedCall::auth(
                Method::GET,
                build_query("/api/files/folder", &params),
                None,
            ))
        }
        ApiCall::OpenFile {
            session,
            project,
            path,
            as_text,
        } => {
            let mut params = place_query_params(session, project, false)?;
            params.push(("path", validate_rel_path(&path, "file path", false)?));
            if as_text {
                params.push(("as_text", "true".into()));
            }
            Ok(ResolvedCall::auth(
                Method::GET,
                build_query("/api/files/open", &params),
                None,
            ))
        }
        ApiCall::SaveFile {
            session,
            project,
            payload,
        } => {
            let params = place_query_params(session, project, false)?;
            Ok(ResolvedCall::auth(
                Method::PUT,
                build_query("/api/files/save", &params),
                Some(payload),
            ))
        }
        ApiCall::CreateFile {
            session,
            project,
            path,
            text,
            is_folder,
        } => {
            let params = place_query_params(session, project, false)?;
            let safe_path = validate_rel_path(&path, "file path", false)?;
            Ok(ResolvedCall::auth(
                Method::POST,
                build_query("/api/files/new", &params),
                Some(serde_json::json!({
                    "path": safe_path,
                    "text": text,
                    "is_folder": is_folder,
                })),
            ))
        }
        ApiCall::RenameFile {
            session,
            project,
            path,
            to,
        } => {
            let params = place_query_params(session, project, false)?;
            let safe_path = validate_rel_path(&path, "source path", false)?;
            let safe_to = validate_rel_path(&to, "destination path", false)?;
            Ok(ResolvedCall::auth(
                Method::POST,
                build_query("/api/files/rename", &params),
                Some(serde_json::json!({ "path": safe_path, "to": safe_to })),
            ))
        }
        ApiCall::DeleteFile {
            session,
            project,
            path,
        } => {
            let params = place_query_params(session, project, false)?;
            let safe_path = validate_rel_path(&path, "file path", false)?;
            Ok(ResolvedCall::auth(
                Method::POST,
                build_query("/api/files/delete", &params),
                Some(serde_json::json!({ "path": safe_path })),
            ))
        }
        ApiCall::UndoFileDelete {
            undo,
            session,
            project,
        } => {
            let safe_undo = validate_identifier(&undo, "undo token")?;
            let params = place_query_params(session, project, true)?;
            Ok(ResolvedCall::auth(
                Method::POST,
                build_query("/api/files/undo", &params),
                Some(serde_json::json!({ "undo": safe_undo })),
            ))
        }
        ApiCall::ListDroppedLines { session, project } => {
            let params = place_query_params(session, project, false)?;
            Ok(ResolvedCall::auth(
                Method::GET,
                build_query("/api/files/dropped", &params),
                None,
            ))
        }
        ApiCall::RestoreDroppedLines {
            id,
            session,
            project,
        } => {
            let safe = validate_identifier(&id, "dropped id")?;
            let params = place_query_params(session, project, false)?;
            Ok(ResolvedCall::auth(
                Method::POST,
                build_query(&format!("/api/files/dropped/{safe}/back"), &params),
                None,
            ))
        }
        ApiCall::DismissDroppedLines {
            id,
            session,
            project,
        } => {
            let safe = validate_identifier(&id, "dropped id")?;
            let params = place_query_params(session, project, false)?;
            Ok(ResolvedCall::auth(
                Method::DELETE,
                build_query(&format!("/api/files/dropped/{safe}"), &params),
                None,
            ))
        }
        ApiCall::SearchFileNames {
            session,
            project,
            query,
            limit,
        } => {
            let mut params = place_query_params(session, project, false)?;
            params.push(("query", validate_query_str(&query, "filename query", 200)?));
            if let Some(l) = limit {
                params.push(("limit", l.clamp(1, 200).to_string()));
            }
            Ok(ResolvedCall::auth(
                Method::GET,
                build_query("/api/files/names", &params),
                None,
            ))
        }
        ApiCall::SearchFileWords {
            session,
            project,
            query,
            case,
            regex,
            whole,
            limit,
        } => {
            let mut params = place_query_params(session, project, false)?;
            params.push(("query", validate_non_empty_query(&query, "word query", 1000)?));
            if case {
                params.push(("case", "true".into()));
            }
            if regex {
                params.push(("regex", "true".into()));
            }
            if whole {
                params.push(("whole", "true".into()));
            }
            if let Some(l) = limit {
                params.push(("limit", l.clamp(1, 1000).to_string()));
            }
            Ok(ResolvedCall::auth(
                Method::GET,
                build_query("/api/files/words", &params),
                None,
            ))
        }
        ApiCall::GetRawFile {
            session,
            project,
            path,
        } => {
            let mut params = place_query_params(session, project, false)?;
            params.push(("path", validate_rel_path(&path, "file path", false)?));
            Ok(ResolvedCall::auth(
                Method::GET,
                build_query("/api/files/raw", &params),
                None,
            ))
        }
        ApiCall::GetFileTable {
            session,
            project,
            path,
            sheet,
            offset,
            limit,
        } => {
            let mut params = place_query_params(session, project, false)?;
            params.push(("path", validate_rel_path(&path, "file path", false)?));
            if let Some(s) = sheet.filter(|v| !v.is_empty()) {
                params.push(("sheet", validate_query_str(&s, "sheet name", 200)?));
            }
            if let Some(o) = offset {
                params.push(("offset", o.to_string()));
            }
            if let Some(l) = limit {
                params.push(("limit", l.max(1).to_string()));
            }
            Ok(ResolvedCall::auth(
                Method::GET,
                build_query("/api/files/table", &params),
                None,
            ))
        }
        ApiCall::GetFileArchive {
            session,
            project,
            path,
            offset,
            limit,
        } => {
            let mut params = place_query_params(session, project, false)?;
            params.push(("path", validate_rel_path(&path, "archive path", false)?));
            if let Some(o) = offset {
                params.push(("offset", o.to_string()));
            }
            if let Some(l) = limit {
                params.push(("limit", l.max(1).to_string()));
            }
            Ok(ResolvedCall::auth(
                Method::GET,
                build_query("/api/files/archive", &params),
                None,
            ))
        }
        ApiCall::GetFileArchiveEntry {
            session,
            project,
            path,
            member,
        } => {
            let mut params = place_query_params(session, project, false)?;
            params.push(("path", validate_rel_path(&path, "archive path", false)?));
            params.push(("member", validate_rel_path(&member, "archive member", false)?));
            Ok(ResolvedCall::auth(
                Method::GET,
                build_query("/api/files/archive/entry", &params),
                None,
            ))
        }
        ApiCall::GetPreview { id } => {
            let safe = validate_identifier(&id, "session id")?;
            Ok(ResolvedCall::auth(
                Method::GET,
                format!("/api/sessions/{safe}/preview"),
                None,
            ))
        }
        ApiCall::PostBrowserResult { id, payload } => {
            let safe = validate_identifier(&id, "session id")?;
            Ok(ResolvedCall::app_auth(
                Method::POST,
                format!("/api/sessions/{safe}/browser/result"),
                Some(payload),
            ))
        }
        ApiCall::ListSimulators => Ok(ResolvedCall::auth(Method::GET, "/api/simulators", None)),
        ApiCall::BootSimulator {
            udid,
            confirm_second,
        } => {
            let safe = validate_identifier(&udid, "simulator udid")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                "/api/simulators/boot",
                Some(serde_json::json!({ "udid": safe, "confirm_second": confirm_second })),
            ))
        }
        ApiCall::TapSimulator { udid, x, y, text } => {
            let safe = validate_identifier(&udid, "simulator udid")?;
            if !x.is_finite() || !y.is_finite() {
                return Err("Invalid tap coordinates.".into());
            }
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/simulators/{safe}/tap"),
                Some(serde_json::json!({ "x": x, "y": y, "text": text })),
            ))
        }
        ApiCall::UpdatePreviewSignIn { payload } => Ok(ResolvedCall::app_auth(
            Method::POST,
            "/api/preview/sign-in",
            Some(payload),
        )),
        ApiCall::GetProof { id } => {
            let safe = validate_identifier(&id, "session id")?;
            Ok(ResolvedCall::auth(
                Method::GET,
                format!("/api/sessions/{safe}/proof"),
                None,
            ))
        }
        ApiCall::PostProof { id, payload } => {
            let safe = validate_identifier(&id, "session id")?;
            Ok(ResolvedCall::app_auth(
                Method::POST,
                format!("/api/sessions/{safe}/proof"),
                Some(payload),
            ))
        }
        ApiCall::GetProofArtifact { id, artifact_id } => {
            let safe = validate_identifier(&id, "session id")?;
            let safe_art = validate_identifier(&artifact_id, "artifact id")?;
            Ok(ResolvedCall::auth(
                Method::GET,
                format!("/api/sessions/{safe}/proof/{safe_art}"),
                None,
            ))
        }
        ApiCall::ListDecisions => Ok(ResolvedCall::auth(Method::GET, "/api/decisions", None)),
        ApiCall::Rules => Ok(ResolvedCall::auth(Method::GET, "/api/rules", None)),
        ApiCall::GetRule { id } => {
            let safe = validate_identifier(&id, "rule id")?;
            Ok(ResolvedCall::auth(
                Method::GET,
                format!("/api/rules/{safe}"),
                None,
            ))
        }
        ApiCall::CreateRule { payload } => {
            Ok(ResolvedCall::auth(Method::POST, "/api/rules", Some(payload)))
        }
        ApiCall::UpdateRule { id, payload } => {
            let safe = validate_identifier(&id, "rule id")?;
            Ok(ResolvedCall::auth(
                Method::PATCH,
                format!("/api/rules/{safe}"),
                Some(payload),
            ))
        }
        ApiCall::DeleteRule {
            id,
            confirm,
            remove_file,
        } => {
            let safe = validate_identifier(&id, "rule id")?;
            Ok(ResolvedCall::auth(
                Method::DELETE,
                format!("/api/rules/{safe}"),
                Some(serde_json::json!({
                    "confirm": confirm,
                    "remove_file": remove_file,
                })),
            ))
        }
        ApiCall::PauseAllRules { paused } => Ok(ResolvedCall::auth(
            Method::POST,
            "/api/rules/pause-all",
            Some(serde_json::json!({ "paused": paused })),
        )),
        ApiCall::PreviewRule {
            sentence,
            project_path,
            zone,
        } => Ok(ResolvedCall::auth(
            Method::POST,
            "/api/rules/preview",
            Some(serde_json::json!({
                "sentence": sentence,
                "project_path": project_path,
                "zone": zone,
            })),
        )),
        ApiCall::EnableRule {
            id,
            enabled,
            expected_hash,
        } => {
            let safe = validate_identifier(&id, "rule id")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/rules/{safe}/enable"),
                Some(serde_json::json!({
                    "enabled": enabled,
                    "expected_hash": expected_hash,
                })),
            ))
        }
        ApiCall::RunRule { id } => {
            let safe = validate_identifier(&id, "rule id")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/rules/{safe}/run"),
                Some(serde_json::json!({ "confirm": true })),
            ))
        }
        ApiCall::GetRuleRuns { id, limit, offset } => {
            let safe = validate_identifier(&id, "rule id")?;
            let mut params = Vec::new();
            if let Some(l) = limit {
                params.push(("limit", l.clamp(1, 200).to_string()));
            }
            if let Some(o) = offset {
                params.push(("offset", o.to_string()));
            }
            Ok(ResolvedCall::auth(
                Method::GET,
                build_query(&format!("/api/rules/{safe}/runs"), &params),
                None,
            ))
        }
        ApiCall::DecideRuleStep {
            id,
            step_run_id,
            payload,
        } => {
            let safe = validate_identifier(&id, "rule id")?;
            let safe_step = validate_identifier(&step_run_id, "step run id")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/rules/{safe}/steps/{safe_step}/decide"),
                Some(payload),
            ))
        }
        ApiCall::RotateRuleHook { id } => {
            let safe = validate_identifier(&id, "rule id")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/rules/{safe}/hook/rotate"),
                None,
            ))
        }
        ApiCall::RuleSuggestions { path } => {
            let route = match path.filter(|v| !v.trim().is_empty()) {
                Some(p) => build_query(
                    "/api/rules/suggestions",
                    &[("path", validate_query_str(p.trim(), "project path", 4096)?)],
                ),
                None => "/api/rules/suggestions".into(),
            };
            Ok(ResolvedCall::auth(Method::GET, route, None))
        }
        ApiCall::CreateRuleSuggestion { payload } => Ok(ResolvedCall::auth(
            Method::POST,
            "/api/rules/suggestions",
            Some(payload),
        )),
        ApiCall::AcceptRuleSuggestion { id, payload } => {
            let safe = validate_identifier(&id, "suggestion id")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/rules/suggestions/{safe}/accept"),
                Some(payload),
            ))
        }
        ApiCall::SnoozeRuleSuggestion { id, days } => {
            let safe = validate_identifier(&id, "suggestion id")?;
            let body = days.map(|d| serde_json::json!({ "days": d.clamp(1, 365) }));
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/rules/suggestions/{safe}/snooze"),
                body,
            ))
        }
        ApiCall::NeverRuleSuggestion { id, reason } => {
            let safe = validate_identifier(&id, "suggestion id")?;
            let body = reason.map(|r| serde_json::json!({ "reason": r }));
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/rules/suggestions/{safe}/never"),
                body,
            ))
        }
        ApiCall::DeleteRuleSuggestion { id } => {
            let safe = validate_identifier(&id, "suggestion id")?;
            Ok(ResolvedCall::auth(
                Method::DELETE,
                format!("/api/rules/suggestions/{safe}"),
                None,
            ))
        }
        ApiCall::ListTerminals { session_id } => {
            let route = match session_id.filter(|v| !v.trim().is_empty()) {
                Some(sid) => format!(
                    "/api/terminals?session={}",
                    validate_identifier(sid.trim(), "session id")?
                ),
                None => "/api/terminals".into(),
            };
            Ok(ResolvedCall::auth(Method::GET, route, None))
        }
        ApiCall::CreateTerminal {
            session_id,
            title,
            cols,
            rows,
        } => {
            let safe = validate_identifier(&session_id, "session id")?;
            Ok(ResolvedCall::auth(
                Method::POST,
                "/api/terminals",
                Some(serde_json::json!({
                    "session_id": safe,
                    "title": title,
                    "cols": cols.clamp(20, 500),
                    "rows": rows.clamp(5, 200),
                })),
            ))
        }
        ApiCall::GetTerminalLog {
            id,
            tail_bytes,
            as_text,
        } => {
            let safe = validate_identifier(&id, "terminal id")?;
            let mut params = Vec::new();
            if let Some(tb) = tail_bytes {
                params.push(("tail_bytes", tb.to_string()));
            }
            if as_text {
                params.push(("as_text", "true".into()));
            }
            Ok(ResolvedCall::auth(
                Method::GET,
                build_query(&format!("/api/terminals/{safe}/log"), &params),
                None,
            ))
        }
        ApiCall::GetTerminalExcerpt { id, text, lines } => {
            let safe = validate_identifier(&id, "terminal id")?;
            let mut body = serde_json::Map::new();
            if let Some(t) = text {
                body.insert("text".into(), serde_json::Value::String(t));
            }
            if let Some(l) = lines {
                body.insert("lines".into(), serde_json::json!(l.min(5000)));
            }
            Ok(ResolvedCall::auth(
                Method::POST,
                format!("/api/terminals/{safe}/excerpt"),
                Some(serde_json::Value::Object(body)),
            ))
        }
        ApiCall::CloseTerminal { id, keep_log } => {
            let safe = validate_identifier(&id, "terminal id")?;
            let route = if keep_log {
                format!("/api/terminals/{safe}?keep_log=true")
            } else {
                format!("/api/terminals/{safe}")
            };
            Ok(ResolvedCall::auth(Method::DELETE, route, None))
        }
    }
}

/// None of them needs quotes.
const HELPER_ARGUMENTS: [&str; 15] = [
    "-I", "-B", "-u", "-X", "utf8", "-m", "hypergravity_server.cli", "--host", "127.0.0.1", "--port", "0", "--no-qr",
    "--no-lms-autostart", "--app-owned", "--paired-lan",
];

fn generate_ephemeral_secrets() -> (Zeroizing<String>, Zeroizing<String>, String) {
    let mut bearer_bytes = [0u8; 32];
    let mut app_secret_bytes = [0u8; 32];
    let mut nonce_bytes = [0u8; 16];

    let mut rng = rand::rng();
    rng.fill_bytes(&mut bearer_bytes);
    rng.fill_bytes(&mut app_secret_bytes);
    rng.fill_bytes(&mut nonce_bytes);

    let bearer = Zeroizing::new(URL_SAFE_NO_PAD.encode(bearer_bytes));
    let app_secret = Zeroizing::new(STANDARD.encode(app_secret_bytes));
    let nonce = nonce_bytes.iter().map(|b| format!("{b:02x}")).collect();
    (bearer, app_secret, nonce)
}

/// First what the installer brings along, then what a developer has.
#[cfg(windows)]
const PYTHON_PLACES: [&str; 2] = ["hypergravity-helper.exe", r".venv\Scripts\python.exe"];
#[cfg(not(windows))]
const PYTHON_PLACES: [&str; 2] = ["bin/hypergravity-helper", ".venv/bin/python"];

fn locate_server_python() -> Result<(PathBuf, PathBuf), String> {
    #[cfg(debug_assertions)]
    if let Ok(custom) = std::env::var("HYPERGRAVITY_SERVER_PYTHON") {
        let py = PathBuf::from(custom);
        if py.is_file() {
            let server_dir = py
                .parent()
                .and_then(|p| p.parent())
                .and_then(|p| p.parent())
                .unwrap_or_else(|| std::path::Path::new("."))
                .to_path_buf();
            return Ok((py, server_dir));
        }
    }

    let mut roots: Vec<PathBuf> = Vec::new();
    if let Ok(exe) = std::env::current_exe() {
        // A package for Linux keeps what the app brings along beside the folder of its program.
        #[cfg(not(windows))]
        if let Some(folder) = exe.parent().and_then(|folder| folder.parent()) {
            roots.push(folder.join("lib").join("Hypergravity"));
        }
        for ancestor in exe.ancestors().skip(1).take(6) {
            roots.push(ancestor.to_path_buf());
        }
    }
    #[cfg(debug_assertions)]
    if let Ok(cwd) = std::env::current_dir() {
        roots.push(cwd.clone());
        for ancestor in cwd.ancestors().skip(1).take(4) {
            roots.push(ancestor.to_path_buf());
        }
    }

    for root in roots {
        let server_dir = root.join("server");
        for place in PYTHON_PLACES {
            let python = server_dir.join(place);
            if python.is_file() {
                return Ok((python, server_dir));
            }
        }
    }

    Err(HELPER_MISSING.to_string())
}

#[cfg(windows)]
fn to_wide_null(s: &std::ffi::OsStr) -> Vec<u16> {
    s.encode_wide().chain(std::iter::once(0)).collect()
}

#[cfg(windows)]
fn create_kill_on_close_job() -> Result<OwnedHandle, String> {
    use windows_sys::Win32::System::JobObjects::{
        CreateJobObjectW, JobObjectExtendedLimitInformation, SetInformationJobObject,
        JOBOBJECT_EXTENDED_LIMIT_INFORMATION, JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
    };

    unsafe {
        let raw = CreateJobObjectW(std::ptr::null(), std::ptr::null());
        if raw.is_null() {
            return Err("Failed to create Windows Job Object.".into());
        }
        let job = OwnedHandle::from_raw_handle(raw as _);

        let mut limits: JOBOBJECT_EXTENDED_LIMIT_INFORMATION = std::mem::zeroed();
        limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;

        let ok = SetInformationJobObject(
            job.as_raw_handle() as _,
            JobObjectExtendedLimitInformation,
            (&limits as *const JOBOBJECT_EXTENDED_LIMIT_INFORMATION).cast(),
            std::mem::size_of::<JOBOBJECT_EXTENDED_LIMIT_INFORMATION>() as u32,
        );
        if ok == 0 {
            return Err("Failed to configure Job Object kill-on-close.".into());
        }
        Ok(job)
    }
}

#[cfg(windows)]
fn create_pipe_pair(parent_writes: bool) -> Result<(OwnedHandle, OwnedHandle), String> {
    use windows_sys::Win32::Foundation::{HANDLE, HANDLE_FLAG_INHERIT, SetHandleInformation, TRUE};
    use windows_sys::Win32::Security::SECURITY_ATTRIBUTES;
    use windows_sys::Win32::System::Pipes::CreatePipe;

    unsafe {
        let mut sa: SECURITY_ATTRIBUTES = std::mem::zeroed();
        sa.nLength = std::mem::size_of::<SECURITY_ATTRIBUTES>() as u32;
        sa.bInheritHandle = TRUE;

        let mut read_h: HANDLE = std::ptr::null_mut();
        let mut write_h: HANDLE = std::ptr::null_mut();
        if CreatePipe(&mut read_h, &mut write_h, &sa, 0) == 0 {
            return Err("Failed to create bootstrap pipe.".into());
        }
        let read_owned = OwnedHandle::from_raw_handle(read_h as _);
        let write_owned = OwnedHandle::from_raw_handle(write_h as _);

        // Parent's side must NEVER be inherited by the child process.
        let parent_side = if parent_writes {
            write_owned.as_raw_handle()
        } else {
            read_owned.as_raw_handle()
        };
        if SetHandleInformation(parent_side as _, HANDLE_FLAG_INHERIT, 0) == 0 {
            return Err("Failed to mark parent pipe handle non-inheritable.".into());
        }

        Ok((read_owned, write_owned))
    }
}

#[cfg(windows)]
fn build_unicode_env_block() -> Vec<u16> {
    let mut entries: Vec<(String, String)> = std::env::vars()
        .filter(|(k, _)| {
            let up = k.to_ascii_uppercase();
            !up.starts_with("VITE_HG_") && !up.starts_with("HYPERGRAVITY_TOKEN")
        })
        .collect();

    entries.push(("HYPERGRAVITY_BOOTSTRAP_PIPE".into(), "1".into()));
    entries.push(("PYTHONUTF8".into(), "1".into()));
    entries.push(("PYTHONUNBUFFERED".into(), "1".into()));
    entries.sort_by(|a, b| a.0.to_ascii_uppercase().cmp(&b.0.to_ascii_uppercase()));

    let mut block: Vec<u16> = Vec::new();
    for (k, v) in entries {
        if k.is_empty() || k.contains('=') || k.contains('\0') || v.contains('\0') {
            continue;
        }
        block.extend(k.encode_utf16());
        block.push(b'=' as u16);
        block.extend(v.encode_utf16());
        block.push(0);
    }
    block.push(0);
    block
}

#[cfg(windows)]
fn spawn_and_bootstrap(generation: u64) -> Result<PrivateServerSession, String> {
    use windows_sys::Win32::Foundation::TRUE;
    use windows_sys::Win32::System::JobObjects::{AssignProcessToJobObject, IsProcessInJob};
    use windows_sys::Win32::System::Threading::{
        CreateProcessW, ResumeThread, TerminateProcess, CREATE_NO_WINDOW, CREATE_SUSPENDED,
        CREATE_UNICODE_ENVIRONMENT, PROCESS_INFORMATION, STARTF_USESTDHANDLES, STARTUPINFOW,
    };

    let (python_exe, server_dir) = locate_server_python()?;
    let (bearer, app_secret, nonce) = generate_ephemeral_secrets();
    let job = create_kill_on_close_job()?;

    let (stdin_read, stdin_write) = create_pipe_pair(true)?;
    let (stdout_read, stdout_write) = create_pipe_pair(false)?;
    let (stderr_read, stderr_write) = create_pipe_pair(false)?;

    let mut cmdline_w: Vec<u16> = format!(
        "\"{}\" {}",
        python_exe.display(),
        HELPER_ARGUMENTS.join(" ")
    )
    .encode_utf16()
    .chain(std::iter::once(0))
    .collect();
    let app_w = to_wide_null(python_exe.as_os_str());
    let cwd_w = to_wide_null(server_dir.as_os_str());
    let env_w = build_unicode_env_block();

    let (process_handle, thread_handle) = unsafe {
        let mut si: STARTUPINFOW = std::mem::zeroed();
        si.cb = std::mem::size_of::<STARTUPINFOW>() as u32;
        si.dwFlags = STARTF_USESTDHANDLES;
        si.hStdInput = stdin_read.as_raw_handle() as _;
        si.hStdOutput = stdout_write.as_raw_handle() as _;
        si.hStdError = stderr_write.as_raw_handle() as _;

        let mut pi: PROCESS_INFORMATION = std::mem::zeroed();
        let created = CreateProcessW(
            app_w.as_ptr(),
            cmdline_w.as_mut_ptr(),
            std::ptr::null(),
            std::ptr::null(),
            TRUE,
            CREATE_NO_WINDOW | CREATE_SUSPENDED | CREATE_UNICODE_ENVIRONMENT,
            env_w.as_ptr().cast(),
            cwd_w.as_ptr(),
            &si,
            &mut pi,
        );
        if created == 0 {
            return Err(format!(
                "CreateProcessW failed starting Hypergravity helper ({}).",
                std::io::Error::last_os_error()
            ));
        }
        (
            OwnedHandle::from_raw_handle(pi.hProcess as _),
            OwnedHandle::from_raw_handle(pi.hThread as _),
        )
    };

    // Close child ends of pipes in parent immediately after CreateProcessW.
    drop(stdin_read);
    drop(stdout_write);
    drop(stderr_write);

    // Assign suspended child to Job Object and verify membership BEFORE resuming execution.
    unsafe {
        if AssignProcessToJobObject(job.as_raw_handle() as _, process_handle.as_raw_handle() as _)
            == 0
        {
            let _ = TerminateProcess(process_handle.as_raw_handle() as _, 1);
            return Err("Failed to assign suspended server process to Job Object.".into());
        }
        let mut in_job: i32 = 0;
        if IsProcessInJob(
            process_handle.as_raw_handle() as _,
            job.as_raw_handle() as _,
            &mut in_job,
        ) == 0
            || in_job == 0
        {
            let _ = TerminateProcess(process_handle.as_raw_handle() as _, 1);
            return Err("Job Object containment verification failed.".into());
        }
        if ResumeThread(thread_handle.as_raw_handle() as _) == u32::MAX {
            let _ = TerminateProcess(process_handle.as_raw_handle() as _, 1);
            return Err("Failed to resume server process.".into());
        }
    }
    drop(thread_handle);

    let managed = ManagedProcess {
        job,
        process: process_handle,
        stdin_pipe: Some(std::fs::File::from(stdin_write)),
    };
    let pipes = (std::fs::File::from(stdout_read), std::fs::File::from(stderr_read));
    bootstrap(generation, managed, pipes, (bearer, app_secret, nonce))
}

/// Hands the helper its secrets over its private input and waits until it says where it listens.
fn bootstrap(
    generation: u64,
    mut managed: ManagedProcess,
    (stdout_file, stderr_file): (std::fs::File, std::fs::File),
    (bearer, app_secret, nonce): (Zeroizing<String>, Zeroizing<String>, String),
) -> Result<PrivateServerSession, String> {
    // Continuously drain stderr so the helper never blocks on diagnostic output.
    std::thread::spawn(move || {
        let mut reader = BufReader::new(stderr_file);
        let mut sink = [0u8; 4096];
        while let Ok(n) = reader.read(&mut sink) {
            if n == 0 {
                break;
            }
        }
    });

    // Send versioned ephemeral bootstrap credentials over private stdin pipe.
    let frame = BootstrapFrame {
        version: 1,
        bearer: bearer.as_str(),
        app_secret: app_secret.as_str(),
        nonce: &nonce,
    };
    let mut payload =
        Zeroizing::new(serde_json::to_string(&frame).map_err(|_| "Bootstrap serialization failed.")?);
    payload.push('\n');
    let stdin_file = managed.stdin_pipe.as_mut().ok_or("The helper has no input pipe.")?;
    stdin_file
        .write_all(payload.as_bytes())
        .and_then(|_| stdin_file.flush())
        .map_err(|err| format!("Failed writing bootstrap frame to server pipe: {err}"))?;
    drop(payload);

    // Wait for authenticated READY line on private stdout pipe with bounded deadline.
    let expected_nonce = nonce.clone();
    let (tx, rx) = std::sync::mpsc::channel::<Result<u16, String>>();
    std::thread::spawn(move || {
        let mut reader = BufReader::new(stdout_file);
        let mut line = Vec::with_capacity(256);
        let mut found_port: Option<u16> = None;

        while found_port.is_none() {
            line.clear();
            let mut limited = (&mut reader).take((MAX_READY_LINE_BYTES + 1) as u64);
            match limited.read_until(b'\n', &mut line) {
                Ok(0) => {
                    let _ = tx.send(Err(
                        "Hypergravity service closed stdout before signaling ready.".into(),
                    ));
                    return;
                }
                Ok(n) if n > MAX_READY_LINE_BYTES => {
                    let _ = tx.send(Err("Server bootstrap frame exceeded 4 KiB limit.".into()));
                    return;
                }
                Ok(_) => {
                    if let Ok(text) = std::str::from_utf8(&line) {
                        let trimmed = text.trim();
                        if let Ok(ready) = serde_json::from_str::<ReadyFrame>(trimmed) {
                            if ready.version == 1
                                && ready.ready
                                && ready.port > 0
                                && ready.nonce == expected_nonce
                            {
                                found_port = Some(ready.port);
                                let _ = tx.send(Ok(ready.port));
                            }
                        }
                    }
                }
                Err(err) => {
                    let _ = tx.send(Err(format!("Failed reading server stdout: {err}")));
                    return;
                }
            }
        }

        // Keep draining stdout after readiness so the pipe never fills.
        let mut sink = [0u8; 4096];
        while let Ok(n) = reader.read(&mut sink) {
            if n == 0 {
                break;
            }
        }
    });

    let bound_port = match rx.recv_timeout(Duration::from_secs(STARTUP_TIMEOUT_SECS)) {
        Ok(Ok(port)) => port,
        Ok(Err(err)) => {
            managed.stop_gracefully();
            return Err(err);
        }
        Err(_) => {
            managed.stop_gracefully();
            return Err(format!(
                "Hypergravity service did not complete authenticated bootstrap within {STARTUP_TIMEOUT_SECS} seconds."
            ));
        }
    };

    if !managed.is_alive() {
        managed.stop_gracefully();
        return Err("Hypergravity service exited immediately after ready handshake.".into());
    }

    Ok(PrivateServerSession {
        port: bound_port,
        bearer,
        app_secret,
        generation,
        process: managed,
    })
}

#[cfg(not(windows))]
fn spawn_and_bootstrap(generation: u64) -> Result<PrivateServerSession, String> {
    use std::os::fd::OwnedFd;
    use std::os::unix::process::CommandExt;
    use std::process::{Command, Stdio};

    let (python, server_dir) = locate_server_python()?;
    let secrets = generate_ephemeral_secrets();
    let mut command = Command::new(&python);
    command
        .args(HELPER_ARGUMENTS)
        .current_dir(&server_dir)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .process_group(0);
    for (name, _) in std::env::vars_os() {
        let upper = name.to_string_lossy().to_ascii_uppercase();
        if upper.starts_with("VITE_HG_") || upper.starts_with("HYPERGRAVITY_TOKEN") {
            command.env_remove(&name);
        }
    }
    command
        .env("HYPERGRAVITY_BOOTSTRAP_PIPE", "1")
        .env("PYTHONUTF8", "1")
        .env("PYTHONUNBUFFERED", "1");
    // When the app is gone, its end of this pipe closes and the helper ends itself. `PR_SET_PDEATHSIG` would not do:
    // it asks for the end of the thread that started the helper, and Tokio lets that one go after a few seconds.
    let mut process = command
        .spawn()
        .map_err(|problem| format!("The Hypergravity helper did not start ({problem})."))?;
    let (Some(input), Some(output), Some(errors)) = (process.stdin.take(), process.stdout.take(), process.stderr.take()) else {
        return Err("The Hypergravity helper has no pipes.".into());
    };
    let managed = ManagedProcess { process: std::sync::Mutex::new(process), stdin_pipe: Some(OwnedFd::from(input).into()) };
    bootstrap(generation, managed, (OwnedFd::from(output).into(), OwnedFd::from(errors).into()), secrets)
}
