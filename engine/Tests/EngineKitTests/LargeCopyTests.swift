// Left empty because standing(of:in:) (LandedPath.swift:691) and Standing (LandedPath.swift:682) are private
// inside LandedWork (actor LandedRun and struct Segment are internal to that target in DeckelCore), and
// engine/DeckelCore/Sources/LandedWork/LandedPath.swift may not be changed in this piece (RESULT.md:3).
// EngineKitTests depends only on EngineKit (engine/Package.swift:13), and @_exported import LandedWork
// (DeckelCore.swift:5) exposes only public declarations.
// An end-to-end 30,000-line, three-merge test can run here via Engine.facts, Engine.project, or
// LandedWorkService.check, but it cannot meet the 5-second limit until LandedPath.swift is changed.
