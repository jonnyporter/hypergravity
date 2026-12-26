import SwiftUI

/// The same kinds of controls once more, made with SwiftUI, because many apps are.
struct SwiftForm: View {
    @State private var guest = ""
    @State private var secret = "hunter2"
    @State private var isLate = false
    @State private var room = "Garden"
    @State private var nights = 2
    @State private var rate = 40.0
    @State private var chosen: String?
    @State private var asks = false

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            TextField("Guest", text: $guest).onSubmit { Report.did("guest", ["to": guest]) }
            SecureField("Door code", text: $secret)
            Toggle("Late arrival", isOn: $isLate)
            Picker("Room", selection: $room) { ForEach(["Garden", "Lake", "Attic"], id: \.self) { Text($0) } }.frame(width: 220)
            Stepper("Nights: \(nights)", value: $nights, in: 1...9)
            Slider(value: $rate, in: 0...100) { Text("Rate") }.frame(width: 260)
            List(["Towels", "Firewood", "Breakfast"], id: \.self, selection: $chosen) { Text($0) }.frame(height: 80)
            HStack {
                Button("Book") { Report.did("booked", ["guest": guest, "room": room, "nights": nights, "late": isLate, "with": chosen ?? ""]) }
                Button("Cancel booking") { asks = true }
                Menu("More") { Button("Print") { Report.did("printed") } }.frame(width: 90)
            }
        }
        .padding()
        .frame(width: 480, height: 400, alignment: .topLeading)
        .alert("Cancel this booking?", isPresented: $asks) {
            Button("Cancel booking", role: .destructive) { Report.did("cancelled") }
            Button("Keep it", role: .cancel) { Report.did("kept") }
        }
        .onChange(of: room) { Report.did("room", ["to": room]) }
        .onChange(of: guest) { Report.did("guest is", ["to": guest]) }
    }
}
