import Foundation
import Testing
@testable import Shared

struct ProjectURLTests {
    @Test func roundTripsEncodedPathsAndSpecialCharacters() {
        let paths = [
            "/",
            "/Users/sam/Developer/harbor-api",
            "/Users/sam/Developer/harbor-api/",
            "/Users/sam/My Projects/c++ & notes #1?v=2=3",
            "/Users/sam/encoded/%2Fliteral",
            "/Users/sam/Projekte/übersicht",
        ]
        for path in paths {
            let url = ProjectURL.url(for: path)
            #expect(url != nil)
            #expect(url?.scheme == "hypergravity")
            #expect(url?.host == "project")
            if path.contains("+") {
                #expect(url?.query?.contains("%2B") == true)
            }
            #expect(url.flatMap(ProjectURL.path(from:)) == path)
        }
    }

    @Test func acceptsCaseInsensitiveComponentsAndRootSlash() {
        let cases = [
            "HYPERGRAVITY://PROJECT?PATH=%2FUsers%2Fsam%2Fapp",
            "hypergravity://project/?path=%2FUsers%2Fsam%2Fapp",
            "hypergravity://project?path=%2FUsers%2Fsam%2Fapp&source=hyg",
        ]
        for raw in cases {
            #expect(ProjectURL.path(from: URL(string: raw)!) == "/Users/sam/app")
        }
    }

    @Test func rejectsMalformedOrUnsafeProjectURLs() {
        #expect(ProjectURL.url(for: "") == nil)
        #expect(ProjectURL.url(for: "relative/path") == nil)
        #expect(ProjectURL.url(for: "/Users/sam/\nrepo") == nil)
        #expect(ProjectURL.url(for: "/Users/sam/\0repo") == nil)

        let rejected = [
            "https://example.com/project?path=%2FUsers%2Fsam%2Fapp",
            "file:///Users/sam/app",
            "hypergravity://pair?path=%2FUsers%2Fsam%2Fapp",
            "hypergravity://project/extra?path=%2FUsers%2Fsam%2Fapp",
            "hypergravity://project",
            "hypergravity://project?path=",
            "hypergravity://project?other=1",
            "hypergravity://project?path=relative/app",
            "hypergravity://project?path=%2FUsers%2Fsam%2Fa&path=%2FUsers%2Fsam%2Fb",
            "hypergravity://user@project?path=%2FUsers%2Fsam%2Fapp",
            "hypergravity://user:pass@project?path=%2FUsers%2Fsam%2Fapp",
            "hypergravity://project?path=%2FUsers%2Fsam%2Fapp#frag",
            "hypergravity://project?path=%2FUsers%2Fsam%2Fapp%0A",
            "hypergravity://project?path=%2FUsers%2Fsam%2Fapp%00",
        ]
        for raw in rejected {
            #expect(ProjectURL.path(from: URL(string: raw)!) == nil)
        }
    }

    @Test func handlesMissingOptionalFieldsAndWebPageLinks() throws {
        let picture = try Made.decode(ProjectPicture.self, [
            "path": "/Users/sam/Developer/harbor-api",
            "name": "harbor-api",
            "has_git": false,
            "headline": "No Git in this folder",
            "pieces": [
                ["id": "wt:1", "title": "Draft", "stage": "working"],
            ],
        ])
        #expect(picture.webPages.isEmpty)
        #expect(picture.pieces.first?.mainClash.isEmpty == true)

        #expect(ProjectGraph.webPageURL(projectPath: picture.path, page: "index.html")?.path == "/Users/sam/Developer/harbor-api/index.html")
        #expect(ProjectGraph.webPageURL(projectPath: picture.path, page: "../outside.html") == nil)
        #expect(ProjectGraph.webPageURL(projectPath: picture.path, page: "/etc/passwd.html") == nil)
        #expect(ProjectGraph.portLinks(for: [5173, 0, 70000, 5173]).map(\.port) == [5173])
    }

    @Test @MainActor func guardsMissingProjectListInitAndCheckpointsRoutes() async {
        let missingRoute = APIError.serverError(statusCode: 404, message: "Not Found")

        let oldHelper = StubProjectHelper(projectsError: missingRoute)
        let list = try? await oldHelper.fetchProjectList()
        #expect(list == ProjectListResult(projects: [], isSupported: false))

        let stepOneHelper = StubProjectHelper(
            picture: ProjectPicture(path: "/Users/sam/app", hasGit: true, target: "main", headline: "Everything is in main"),
            initGitError: missingRoute,
            checkpointsError: missingRoute
        )
        let work = ProjectWork(path: "/Users/sam/app", client: stepOneHelper)
        await work.load()
        #expect(work.capabilities.projects)
        #expect(!work.capabilities.checkpoints)
        #expect(work.checkpoints.isEmpty)
        #expect(work.problem == nil)

        await stepOneHelper.setPicture(ProjectPicture(path: "/Users/sam/app", hasGit: false, headline: "No Git in this folder"))
        await work.load()
        #expect(work.mainButton(sessions: []) == .startGit)
        await work.startGit()
        #expect(!work.capabilities.initGit)
        #expect(work.mainButton(sessions: []) == nil)
        #expect(work.problem == nil)
    }

    @Test func searchCopyDraftsArePlain() {
        for text in [Copy.Project.searchPlaceholder, Copy.Project.searchNoMatch] {
            #expect(!text.isEmpty)
            #expect(!text.contains("\u{2014}"))
            #expect(!text.contains("!"))
        }
    }
}

private actor StubProjectHelper: ProjectHelper {
    private var picture: ProjectPicture?
    private var projectsError: Error?
    private var initGitError: Error?
    private var checkpointsError: Error?

    init(
        picture: ProjectPicture? = nil,
        projectsError: Error? = nil,
        initGitError: Error? = nil,
        checkpointsError: Error? = nil
    ) {
        self.picture = picture
        self.projectsError = projectsError
        self.initGitError = initGitError
        self.checkpointsError = checkpointsError
    }

    func setPicture(_ value: ProjectPicture) {
        picture = value
    }

    func fetchProjects() async throws -> [ProjectRow] {
        if let projectsError { throw projectsError }
        return []
    }

    func fetchProject(path: String) async throws -> ProjectPicture {
        if let picture { return picture }
        throw APIError.serverError(statusCode: 404, message: "Not Found")
    }

    func changeProject(_ change: ProjectChange, path: String) async throws -> ProjectPicture {
        try await fetchProject(path: path)
    }

    func fetchPiece(_ id: String, project path: String) async throws -> WorkPiece {
        WorkPiece(id: id)
    }

    func setChecksByItself(_ isOn: Bool, project path: String) async throws {}

    func initProjectGit(path: String) async throws -> ProjectPicture {
        if let initGitError { throw initGitError }
        return try await fetchProject(path: path)
    }

    func fetchRunning() async throws -> [ProjectProgram] { [] }

    func stopProgram(pid: Int, startedAt: String, force: Bool) async throws -> StoppedProgram {
        StoppedProgram(hasEnded: true, line: "")
    }

    func fetchCheckpoints(path: String) async throws -> [ProjectCheckpoint] {
        if let checkpointsError { throw checkpointsError }
        return []
    }

    func saveCheckpoint(label: String?, path: String) async throws -> ProjectCheckpoint {
        throw APIError.serverError(statusCode: 404, message: "Not Found")
    }

    func previewCheckpoint(id: String, files: [String]?, path: String) async throws -> ProjectCheckpointPreview {
        throw APIError.serverError(statusCode: 404, message: "Not Found")
    }

    func restoreCheckpoint(id: String, files: [String]?, isUndo: Bool, path: String) async throws -> ProjectCheckpointRestore {
        throw APIError.serverError(statusCode: 404, message: "Not Found")
    }

    func carryOut(_ step: Work.Action, sessionID: String, shown work: Work?, message: String?) async throws -> Work? {
        nil
    }

    func cleanUpSession(id: String) async throws -> Work? { nil }
}
