import AVFoundation
import PhotosUI
import SwiftUI

/// What goes along with a message: photos, what the camera sees, and documents. Both boxes have it.
struct AttachButton: View {
    /// Where documents go before their message. An older helper takes none, so they are not offered.
    let documents: APIClient?
    var seesPictures = true
    @Binding var draft: String
    @Binding var pictures: [String]
    @Binding var isAddingPictures: Bool
    /// One of them covers the box.
    var opens: () -> Void = {}
    let fail: (String) -> Void

    /// It stands in the middle of the first line of the words beside it, and its touch area reaches out of that.
    @ScaledMetric(relativeTo: .body) private var line: CGFloat = 22
    @State private var picksPhotos = false
    @State private var usesCamera = false
    @State private var picksFiles = false
    @State private var picked: [PhotosPickerItem] = []
    @State private var adding: Task<Void, Never>?

    var body: some View {
        MoreMenu(icon: .attach, label: Copy.Given.add) {
            if seesPictures {
                looks
            } else {
                Section(Copy.Screen.labelThisModelDoesnTSupportImagesChoose) { looks }
            }
            if documents != nil { choice(Copy.Given.files, .folder) { picksFiles = true } }
        }
        .disabled(isAddingPictures)
        .padding(.vertical, (line - 44) / 2)
        .padding(.trailing, -11)
        .photosPicker(isPresented: $picksPhotos, selection: $picked,
                      maxSelectionCount: max(1, ChatModel.mostPictures - pictures.count), matching: .images)
        .onChange(of: picked) { _, items in
            guard !items.isEmpty else { return }
            picked = []
            add(items.map { item in
                {
                    if let data = try? await item.loadTransferable(type: Data.self) { return data }
                    return try? await item.loadTransferable(type: PickedPicture.self)?.data
                }
            })
        }
        .fileImporter(isPresented: $picksFiles, allowedContentTypes: [.item], allowsMultipleSelection: true) { result in
            if case let .success(files) = result { take(files) }
        }
        .fullScreenCover(isPresented: $usesCamera) {
            CameraPicture { data in add([{ data }]) }.ignoresSafeArea()
        }
        .onChange(of: picksPhotos || usesCamera || picksFiles) { _, isOpen in if isOpen { opens() } }
        .onDisappear { adding?.cancel() }
    }

    /// What a model looks at.
    @ViewBuilder private var looks: some View {
        choice(Copy.Given.photos, .picture, isOn: seesPictures) { picksPhotos = true }
        if UIImagePickerController.isSourceTypeAvailable(.camera) {
            choice(Copy.Given.camera, .capture, isOn: seesPictures) { openCamera() }
        }
    }

    private func choice(_ title: String, _ icon: Icon, isOn: Bool = true, _ action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Label { Text(title) } icon: { MenuIcon.image(icon, color: isOn ? HG.ink : HG.dim) }
        }
        .disabled(!isOn)
    }

    private func openCamera() {
        switch AVCaptureDevice.authorizationStatus(for: .video) {
        case .denied, .restricted: fail(Copy.Given.cameraOff)
        default: usesCamera = true
        }
    }

    /// From Files. A picture goes as a picture, so that a model looks at it.
    private func take(_ files: [URL]) {
        let shown = seesPictures ? files.filter(GivenFile.isPicture) : []
        let room = GivenFile.most - PastedDraft(draft).given.count, others = files.filter { !shown.contains($0) }
        let given = others.prefix(max(0, room)).map { GivenFiles.shared.keep($0) }
        if others.count > given.count { fail(Copy.Given.most(GivenFile.most)) }
        if !given.isEmpty {
            draft = PastedDraft.add(given, to: draft)
            GivenFiles.shared.begin(given, through: documents)
        }
        if !shown.isEmpty { add(shown.map { file in { await GivenFiles.data(of: file) } }) }
    }

    private func add(_ found: [() async -> Data?]) {
        adding?.cancel()
        adding = Task {
            isAddingPictures = true
            defer { isAddingPictures = false }
            var failed = 0, skipped = 0
            for data in found {
                let encoded = if let data = await data() { await ImageEncodingHelper.encodeJPEGDataURLOffMain(from: data) } else { String?.none }
                if Task.isCancelled { return }
                guard let encoded else {
                    failed += 1
                    continue
                }
                guard pictures.count < ChatModel.mostPictures else {
                    skipped += 1
                    continue
                }
                if !pictures.contains(encoded) { pictures.append(encoded) }
            }
            if failed > 0 {
                fail(failed == 1 ? Copy.Screen.labelCouldnTReadImage : Copy.Screen.labelCouldnTReadImages("\(failed)"))
            } else if skipped > 0 {
                fail(Copy.Screen.labelAMessageCanIncludeAtMostImages("\(ChatModel.mostPictures)"))
            }
        }
    }
}

/// A menu of the system takes only pictures, so the app's own signs go in as such.
enum MenuIcon {
    @MainActor static func image(_ icon: Icon, size: CGFloat = 22, color: Color = HG.ink) -> Image? {
        let scale = UITraitCollection.current.displayScale
        return IconBody.image(icon, size: size, scale: scale, color: RGB(color)).map {
            Image(uiImage: UIImage(cgImage: $0, scale: scale, orientation: .up).withRenderingMode(.alwaysOriginal))
        }
    }
}

private struct PickedPicture: Transferable {
    let data: Data

    static var transferRepresentation: some TransferRepresentation {
        DataRepresentation(importedContentType: .image) { PickedPicture(data: $0) }
    }
}

/// The camera of the system.
private struct CameraPicture: UIViewControllerRepresentable {
    let take: (Data) -> Void
    @Environment(\.dismiss) private var dismiss

    func makeUIViewController(context: Context) -> UIImagePickerController {
        let camera = UIImagePickerController()
        camera.sourceType = .camera
        camera.delegate = context.coordinator
        return camera
    }

    func updateUIViewController(_ camera: UIImagePickerController, context: Context) {}

    func makeCoordinator() -> Watcher { Watcher(page: self) }

    final class Watcher: NSObject, UIImagePickerControllerDelegate, UINavigationControllerDelegate {
        let page: CameraPicture
        init(page: CameraPicture) { self.page = page }

        func imagePickerController(_ camera: UIImagePickerController, didFinishPickingMediaWithInfo info: [UIImagePickerController.InfoKey: Any]) {
            if let data = (info[.originalImage] as? UIImage)?.jpegData(compressionQuality: 0.95) { page.take(data) }
            page.dismiss()
        }

        func imagePickerControllerDidCancel(_ camera: UIImagePickerController) { page.dismiss() }
    }
}
