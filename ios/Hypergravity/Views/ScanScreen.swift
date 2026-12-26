import AVFoundation
import SwiftUI
import UIKit

/// The camera with a round finder. It reads one code at a time and tries again after a problem.
struct ScanScreen: View {
    /// A code was read and the Mac behind it is being looked for.
    var isLooking = false
    var problem: String?
    let onScan: (String) -> Void
    let onPaste: () -> Void

    @Environment(\.openURL) private var openURL
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.dynamicTypeSize) private var typeSize
    @Environment(\.verticalSizeClass) private var heightClass
    @Environment(\.bottomSpace) private var bottomSpace
    @Environment(\.accessibilityReduceTransparency) private var reduceTransparency
    @Environment(\.colorSchemeContrast) private var contrast

    @State private var cameraPermissionDenied = Self.isCameraDenied
    @State private var cameraUnavailable = false
    @State private var isTorchOn = false
    @State private var scanHapticCount = 0
    @State private var wordsHeight: CGFloat = 100

    private static var isCameraDenied: Bool {
        let status = AVCaptureDevice.authorizationStatus(for: .video)
        return status == .denied || status == .restricted
    }

    private var hasCameraHardware: Bool {
        #if targetEnvironment(simulator)
        return false
        #else
        return !cameraUnavailable && AVCaptureDevice.default(for: .video) != nil
        #endif
    }

    private var hasTorch: Bool {
        #if targetEnvironment(simulator)
        return false
        #else
        return AVCaptureDevice.default(for: .video)?.hasTorch == true
        #endif
    }

    private var isShowingCamera: Bool {
        hasCameraHardware && !cameraPermissionDenied
    }

    private var isBottomInPage: Bool {
        typeSize.isAccessibilitySize || heightClass == .compact
    }

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: Copy.Screen.labelScanCode) {
                if isShowingCamera && hasTorch {
                    Button(isTorchOn ? Copy.Screen.labelLightOff : Copy.Screen.labelLightOn) {
                        isTorchOn.toggle()
                    }
                    .buttonStyle(.quiet(isTorchOn ? HG.ink : HG.muted, .label, alignment: .trailing))
                    .accessibilityHint(isTorchOn ? Copy.Screen.labelTurnsTheCameraLightOff : Copy.Screen.labelTurnsTheCameraLightOn)
                }
            }

            GeometryReader { proxy in
                let maxFinder = min(310, max(200, proxy.size.width - Space.side * 2))
                let extraBottom: CGFloat = isBottomInPage ? 84 : 0
                let tightOverhead = 16 + 20 + wordsHeight + 16 + extraBottom
                let finderSize = min(maxFinder, max(200, proxy.size.height - tightOverhead))
                let idealOverhead = 74 + 40 + wordsHeight + 16 + extraBottom
                let topGap: CGFloat = proxy.size.height >= finderSize + idealOverhead
                    ? 74
                    : max(16, min(74, (proxy.size.height - finderSize - wordsHeight - 36 - extraBottom) * 0.5))
                let belowGap: CGFloat = proxy.size.height >= finderSize + 40 + wordsHeight + 48 + extraBottom
                    ? 40
                    : 20

                ScrollView {
                    VStack(spacing: 0) {
                        finder(size: finderSize)
                            .padding(.top, topGap)

                        wordsBlock
                            .padding(.top, belowGap)
                            .background {
                                GeometryReader { wordsProxy in
                                    Color.clear.preference(key: WordsHeightKey.self, value: wordsProxy.size.height)
                                }
                            }

                        if isBottomInPage {
                            pasteButton
                                .padding(.horizontal, Space.side)
                                .padding(.top, 24)
                        }
                    }
                    .frame(maxWidth: ScreenWidth.column)
                    .frame(maxWidth: .infinity)
                    .padding(.bottom, isBottomInPage ? 24 : 16)
                }
                .scrollBounceBehavior(.basedOnSize)
            }

            if !isBottomInPage {
                pasteButton
                    .padding(.horizontal, Space.side)
                    .padding(.top, 10)
                    .padding(.bottom, bottomSpace)
                    .frame(maxWidth: ScreenWidth.column)
            }
        }
        .onPreferenceChange(WordsHeightKey.self) { height in
            if abs(wordsHeight - height) > 1 {
                wordsHeight = height
            }
        }
        .backgroundPreferenceValue(FinderBoundsKey.self) { anchor in
            dimmingOverlay(anchor: anchor)
        }
        .background {
            cameraLayer
        }
        .screen()
        .sensoryFeedback(.success, trigger: scanHapticCount)
        .onChange(of: scenePhase) { _, phase in
            if phase == .active && cameraPermissionDenied {
                if AVCaptureDevice.authorizationStatus(for: .video) == .authorized {
                    cameraPermissionDenied = false
                }
            }
        }
        .onDisappear {
            isTorchOn = false
        }
    }

    @ViewBuilder
    private func finder(size: CGFloat) -> some View {
        Group {
            if isShowingCamera {
                OrbitRing(size: size, dotSize: 14, lineWidth: 2, color: HG.ink, period: 14)
            } else {
                Circle()
                    .strokeBorder(HG.dim, lineWidth: 2)
                    .frame(width: size, height: size)
            }
        }
        .anchorPreference(key: FinderBoundsKey.self, value: .bounds) { $0 }
        .accessibilityHidden(true)
    }

    private var wordsBlock: some View {
        let sidePadding: CGFloat = typeSize.isAccessibilitySize ? Space.side : 44

        return VStack(spacing: 10) {
            if !hasCameraHardware {
                Text(Copy.Screen.labelNoCameraAvailableOnThisDevice)
                    .type(.lead)
                    .foregroundStyle(HG.ink)
                    .multilineTextAlignment(.center)
                Text(Copy.FirstStart.pairMacRequirement)
                    .type(.small)
                    .foregroundStyle(HG.muted)
                    .multilineTextAlignment(.center)
                    .fixedSize(horizontal: false, vertical: true)
                Text(PermissionHint.iosLocalNetwork.text)
                    .type(.label)
                    .foregroundStyle(HG.dim)
                    .multilineTextAlignment(.center)
                    .fixedSize(horizontal: false, vertical: true)
            } else if cameraPermissionDenied {
                Text(Copy.Screen.labelCameraAccessIsOffForHypergravity)
                    .type(.lead)
                    .foregroundStyle(HG.ink)
                    .multilineTextAlignment(.center)
                Text(PermissionHint.iosCamera.text)
                    .type(.small)
                    .foregroundStyle(HG.muted)
                    .multilineTextAlignment(.center)
                    .fixedSize(horizontal: false, vertical: true)

                Button(Copy.Screen.labelOpenSettings) {
                    if let url = URL(string: UIApplication.openSettingsURLString) {
                        openURL(url)
                    }
                }
                .buttonStyle(.pill(.filled, height: 48, fillsWidth: false))
                .padding(.top, 10)
            } else if isLooking {
                HStack(spacing: 12) {
                    StatusMark(kind: .working, size: 18)
                    Text(Copy.Screen.labelConnectingToYourMac).type(.lead).foregroundStyle(HG.ink)
                }
                .accessibilityElement(children: .combine)
                Text(PermissionHint.iosLocalNetwork.text)
                    .type(.label)
                    .foregroundStyle(HG.dim)
                    .multilineTextAlignment(.center)
                    .fixedSize(horizontal: false, vertical: true)
            } else if let problem {
                Text(problem)
                    .type(.small)
                    .foregroundStyle(HG.bad)
                    .multilineTextAlignment(.center)
                    .fixedSize(horizontal: false, vertical: true)
            } else {
                Text(Copy.Screen.labelPointYourCameraAtThePairingCode)
                    .type(.lead)
                    .foregroundStyle(HG.ink)
                    .multilineTextAlignment(.center)

                Text(Copy.FirstStart.pairMacRequirement)
                    .type(.small)
                    .foregroundStyle(HG.muted)
                    .multilineTextAlignment(.center)
                    .fixedSize(horizontal: false, vertical: true)

                Text(PermissionHint.iosLocalNetwork.text)
                    .type(.label)
                    .foregroundStyle(HG.dim)
                    .multilineTextAlignment(.center)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .frame(maxWidth: .infinity)
        .padding(.horizontal, sidePadding)
    }

    private var pasteButton: some View {
        Button(Copy.Screen.labelPastePairingLink, action: onPaste)
            .buttonStyle(.pill(.outlined))
    }

    @ViewBuilder
    private var cameraLayer: some View {
        if isShowingCamera {
            ScanCameraView(
                isTorchOn: $isTorchOn,
                isReading: !isLooking,
                onScan: { code in
                    scanHapticCount += 1
                    onScan(code)
                },
                onPermissionDenied: {
                    isTorchOn = false
                    cameraPermissionDenied = true
                },
                onCameraUnavailable: {
                    isTorchOn = false
                    cameraUnavailable = true
                }
            )
            .ignoresSafeArea()
            .allowsHitTesting(false)
            .accessibilityHidden(true)
        }
    }

    @ViewBuilder
    private func dimmingOverlay(anchor: Anchor<CGRect>?) -> some View {
        if isShowingCamera, let anchor {
            GeometryReader { proxy in
                let hole = proxy[anchor].insetBy(dx: 1, dy: 1)
                let cutout = Path { path in
                    path.addRect(CGRect(origin: .zero, size: proxy.size))
                    path.addEllipse(in: hole)
                }
                // Dark enough to read the words over a bright screen.
                let opaque = reduceTransparency || contrast == .increased
                cutout.fill(Color.black.opacity(opaque ? 1 : 0.68), style: FillStyle(eoFill: true))
            }
            .ignoresSafeArea()
            .allowsHitTesting(false)
            .accessibilityHidden(true)
        }
    }
}

private struct FinderBoundsKey: PreferenceKey {
    static let defaultValue: Anchor<CGRect>? = nil
    static func reduce(value: inout Anchor<CGRect>?, nextValue: () -> Anchor<CGRect>?) {
        value = nextValue() ?? value
    }
}

private struct WordsHeightKey: PreferenceKey {
    static let defaultValue: CGFloat = 0
    static func reduce(value: inout CGFloat, nextValue: () -> CGFloat) {
        let next = nextValue()
        if next > 0 { value = next }
    }
}

private struct ScanCameraView: UIViewControllerRepresentable {
    @Binding var isTorchOn: Bool
    let isReading: Bool
    let onScan: (String) -> Void
    let onPermissionDenied: () -> Void
    let onCameraUnavailable: () -> Void

    func makeUIViewController(context: Context) -> ScanCameraController {
        let controller = ScanCameraController()
        controller.onCodeScanned = onScan
        controller.onPermissionDenied = onPermissionDenied
        controller.onCameraUnavailable = onCameraUnavailable
        return controller
    }

    func updateUIViewController(_ uiViewController: ScanCameraController, context: Context) {
        uiViewController.onCodeScanned = onScan
        uiViewController.onPermissionDenied = onPermissionDenied
        uiViewController.onCameraUnavailable = onCameraUnavailable
        uiViewController.setTorch(on: isTorchOn)
        uiViewController.setReading(isReading)
    }
}

private final class ScanCameraController: UIViewController, AVCaptureMetadataOutputObjectsDelegate {
    var onCodeScanned: ((String) -> Void)?
    var onPermissionDenied: (() -> Void)?
    var onCameraUnavailable: (() -> Void)?

    private let captureSession = AVCaptureSession()
    private var previewLayer: AVCaptureVideoPreviewLayer?
    private var hasReportedCode = false
    private var isReading = true
    private let sessionQueue = DispatchQueue(label: "hypergravity.scan.session")
    private var isConfigured = false
    private var isActive = false

    override func viewDidLoad() {
        super.viewDidLoad()
        view.backgroundColor = .black
        checkPermissionAndConfigure()
    }

    override func viewDidLayoutSubviews() {
        super.viewDidLayoutSubviews()
        previewLayer?.frame = view.bounds
    }

    override func viewWillAppear(_ animated: Bool) {
        super.viewWillAppear(animated)
        hasReportedCode = false
        sessionQueue.async { [weak self] in
            guard let self else { return }
            self.isActive = true
            guard self.isConfigured, !self.captureSession.isRunning else { return }
            self.captureSession.startRunning()
        }
    }

    override func viewWillDisappear(_ animated: Bool) {
        super.viewWillDisappear(animated)
        setTorch(on: false)
        sessionQueue.async { [weak self] in
            guard let self else { return }
            self.isActive = false
            guard self.captureSession.isRunning else { return }
            self.captureSession.stopRunning()
        }
    }

    /// After a code that did not work the camera starts again, a moment later, so the same
    /// code is not read over and over.
    func setReading(_ on: Bool) {
        guard isReading != on else { return }
        isReading = on
        if on { readAgainSoon() }
    }

    private func readAgainSoon() {
        DispatchQueue.main.asyncAfter(deadline: .now() + 1.5) { [weak self] in self?.readAgain() }
    }

    private func readAgain() {
        guard isReading else { return }
        hasReportedCode = false
        sessionQueue.async { [weak self] in
            guard let self, self.isActive, self.isConfigured, !self.captureSession.isRunning else { return }
            self.captureSession.startRunning()
        }
    }

    func setTorch(on: Bool) {
        sessionQueue.async {
            guard let device = AVCaptureDevice.default(for: .video), device.hasTorch else { return }
            let desiredMode: AVCaptureDevice.TorchMode = on ? .on : .off
            guard device.torchMode != desiredMode else { return }
            do {
                try device.lockForConfiguration()
                device.torchMode = desiredMode
                device.unlockForConfiguration()
            } catch {
                // Hardware may refuse torch changes while the session is settling.
            }
        }
    }

    private func checkPermissionAndConfigure() {
        switch AVCaptureDevice.authorizationStatus(for: .video) {
        case .authorized:
            configureCaptureSession()
        case .notDetermined:
            AVCaptureDevice.requestAccess(for: .video) { [weak self] granted in
                DispatchQueue.main.async {
                    if granted {
                        self?.configureCaptureSession()
                    } else {
                        self?.onPermissionDenied?()
                    }
                }
            }
        default:
            DispatchQueue.main.async { [weak self] in
                self?.onPermissionDenied?()
            }
        }
    }

    private func configureCaptureSession() {
        sessionQueue.async { [weak self] in
            guard let self else { return }
            guard let videoDevice = AVCaptureDevice.default(for: .video),
                  let videoInput = try? AVCaptureDeviceInput(device: videoDevice),
                  self.captureSession.canAddInput(videoInput) else {
                DispatchQueue.main.async { [weak self] in
                    self?.onCameraUnavailable?()
                }
                return
            }

            self.captureSession.beginConfiguration()
            self.captureSession.addInput(videoInput)

            let metadataOutput = AVCaptureMetadataOutput()
            if self.captureSession.canAddOutput(metadataOutput) {
                self.captureSession.addOutput(metadataOutput)
                metadataOutput.setMetadataObjectsDelegate(self, queue: DispatchQueue.main)
                if metadataOutput.availableMetadataObjectTypes.contains(.qr) {
                    metadataOutput.metadataObjectTypes = [.qr]
                }
            }
            self.captureSession.commitConfiguration()
            self.isConfigured = true

            DispatchQueue.main.async { [weak self] in
                guard let self else { return }
                let preview = AVCaptureVideoPreviewLayer(session: self.captureSession)
                preview.videoGravity = .resizeAspectFill
                preview.frame = self.view.bounds
                self.view.layer.insertSublayer(preview, at: 0)
                self.previewLayer = preview
            }

            if self.isActive && !self.captureSession.isRunning {
                self.captureSession.startRunning()
            }
        }
    }

    func metadataOutput(
        _ output: AVCaptureMetadataOutput,
        didOutput metadataObjects: [AVMetadataObject],
        from connection: AVCaptureConnection
    ) {
        guard !hasReportedCode,
              let readable = metadataObjects.first as? AVMetadataMachineReadableCodeObject,
              let value = readable.stringValue,
              !value.isEmpty else {
            return
        }
        hasReportedCode = true
        setTorch(on: false)
        sessionQueue.async { [weak self] in
            self?.captureSession.stopRunning()
        }
        onCodeScanned?(value)
        // Holds only if the code was not taken up.
        readAgainSoon()
    }
}
