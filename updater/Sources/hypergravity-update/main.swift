import Darwin
import UpdateKit

guard CommandLine.arguments.count == 1 else { exit(64) }
exit(UpdateProgram.run())
