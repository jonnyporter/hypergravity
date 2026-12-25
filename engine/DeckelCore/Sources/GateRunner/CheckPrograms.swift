import CommandRunner
import Foundation

/// Programs that need to be called a little differently in a check. A folder with these comes first in its PATH, so they
/// are also found when a script or a Makefile of the project calls them.
///
/// - Xcode keeps what it builds in the person's library, for every folder anew. For a copy that would lie there forever.
/// - Swift and Xcode put a sandbox of their own around what they start, and there cannot be one inside of another.
enum CheckPrograms {
    static func folder(in scratch: URL, isInSandbox: Bool) throws -> URL {
        let folder = scratch.appendingPathComponent("bin", isDirectory: true)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        if isInSandbox { try write("swift", swift, to: folder) }
        let products = scratch.appendingPathComponent("DerivedData").path
        try write("xcodebuild", xcodebuild(products: products, more: isInSandbox ? withoutSandbox : ""), to: folder)
        return folder
    }

    private static func write(_ name: String, _ script: String, to folder: URL) throws {
        let real = ToolResolver.shared.resolveExecutable(name), file = folder.appendingPathComponent(name)
        guard real.hasPrefix("/") else { return }
        try Data("#!/bin/sh\nreal='\(real)'\n\(script)".utf8).write(to: file)
        try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: file.path)
    }

    private static let swift = """
    case "$1" in
        build|test|run|package) what=$1; shift; exec "$real" "$what" --disable-sandbox "$@" ;;
    esac
    exec "$real" "$@"

    """

    private static let withoutSandbox = " -IDEPackageSupportDisableManifestSandbox=YES -IDEPackageSupportDisablePluginExecutionSandbox=YES"
        + " 'OTHER_SWIFT_FLAGS=$(inherited) -disable-sandbox' ENABLE_USER_SCRIPT_SANDBOXING=NO"

    /// Only where it builds something. A question about the project stays as it is.
    private static func xcodebuild(products: String, more: String) -> String {
        """
        builds=
        for word in "$@"; do
            case "$word" in
                build|test|analyze|archive|build-for-testing|test-without-building|docbuild) builds=yes ;;
                -version|-list|-show*|-help|-usage) builds=; break ;;
            esac
        done
        [ -n "$builds" ] || exec "$real" "$@"
        case " $* " in *" -derivedDataPath "*) ;; *) set -- "$@" -derivedDataPath '\(products)' ;; esac
        exec "$real" "$@"\(more)

        """
    }
}
