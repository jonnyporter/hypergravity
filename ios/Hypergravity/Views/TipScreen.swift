import StoreKit
import SwiftUI

struct TipScreen: View {
    @EnvironmentObject private var tipJar: TipJarManager
    @Environment(\.dismiss) private var dismiss
    @Environment(\.dynamicTypeSize) private var typeSize
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    @State private var selectedID: String = TipJarManager.tiers.count > 2
        ? TipJarManager.tiers[2].id
        : (TipJarManager.tiers.first?.id ?? "")
    @State private var isTippingAgain = false
    @State private var tapHapticCount = 0
    @State private var celebrationHapticCount = 0

    private static let circleSizes: [CGFloat] = [26, 46, 66, 90]

    private var isShowingThankYou: Bool {
        (tipJar.justDonated || tipJar.hasDonated) && !isTippingAgain
    }

    private var isPurchasing: Bool {
        tipJar.purchasingProductID != nil
    }

    private var isStoreUnavailable: Bool {
        tipJar.hasLoadedProducts && tipJar.products.isEmpty
    }

    private var selectedTier: TipTierDescriptor? {
        TipJarManager.tiers.first { $0.id == selectedID }
    }

    var body: some View {
        let productsByID = tipJar.productsByID
        let selectedProduct = selectedTier.flatMap { productsByID[$0.id] }
        let chosenPrice = selectedProduct?.displayPrice ?? selectedTier?.fallbackPrice ?? ""

        VStack(spacing: 0) {
            head
            ScreenPage {
                if isShowingThankYou {
                    thankYouContent
                } else {
                    tiersContent(productsByID: productsByID)
                }
            } bottom: {
                if isShowingThankYou {
                    thankYouBottom
                } else {
                    tiersBottom(selectedProduct: selectedProduct, chosenPrice: chosenPrice)
                }
            }
        }
        .screen()
        .sensoryFeedback(.impact(flexibility: .soft, intensity: 0.7), trigger: tapHapticCount)
        .sensoryFeedback(.success, trigger: celebrationHapticCount)
        .onChange(of: tipJar.justDonated) { _, donated in
            if donated {
                isTippingAgain = false
                celebrationHapticCount += 1
            }
        }
        .task {
            if tipJar.products.isEmpty {
                await tipJar.loadProducts()
            }
        }
        .onDisappear {
            tipJar.dismissPrompt()
        }
    }

    private var head: some View {
        HStack(spacing: 8) {
            BackButton(action: close)
            Spacer(minLength: 8)
        }
        .frame(minHeight: 44)
        .padding(.top, 3)
        .padding(.leading, 12)
        .padding(.trailing, Space.side)
        .frame(maxWidth: ScreenWidth.column)
        .frame(maxWidth: .infinity)
    }

    private func tiersContent(productsByID: [String: Product]) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            Text(Copy.Screen.labelLeaveATip)
                .type(.serifTitle)
                .foregroundStyle(HG.ink)
                .frame(maxWidth: .infinity, alignment: .leading)
                .accessibilityAddTraits(.isHeader)

            Text(Copy.Screen.labelHypergravityAndTheRelayAreFreeA)
                .type(.body)
                .foregroundStyle(HG.muted)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.top, 12)
                .padding(.bottom, 22)

            ForEach(Array(TipJarManager.tiers.enumerated()), id: \.element.id) { index, tier in
                let product = productsByID[tier.id]
                let diameter = Self.circleSizes.indices.contains(index) ? Self.circleSizes[index] : 66
                tierRow(
                    tier: tier,
                    title: product?.displayName ?? tier.title,
                    price: product?.displayPrice ?? tier.fallbackPrice,
                    diameter: diameter
                )
            }
        }
        .padding(.horizontal, Space.side)
        .padding(.top, 8)
    }

    private func tierRow(
        tier: TipTierDescriptor,
        title: String,
        price: String,
        diameter: CGFloat
    ) -> some View {
        let isSelected = selectedID == tier.id
        let minHeight = max(64, diameter + 16)

        return Button {
            selectedID = tier.id
            tapHapticCount += 1
        } label: {
            HStack(spacing: 18) {
                Group {
                    if isSelected {
                        Circle().fill(HG.accent)
                    } else {
                        Circle().strokeBorder(HG.muted, lineWidth: 1.5)
                    }
                }
                .frame(width: diameter, height: diameter)
                .frame(width: 92)
                .accessibilityHidden(true)

                if typeSize.isAccessibilitySize {
                    VStack(alignment: .leading, spacing: 4) {
                        Text(title)
                            .type(isSelected ? .rowStrong : .row)
                            .foregroundStyle(HG.ink)
                        Text(price)
                            .type(.mono)
                            .foregroundStyle(HG.muted)
                    }
                    .multilineTextAlignment(.leading)
                    .frame(maxWidth: .infinity, alignment: .leading)
                } else {
                    Text(title)
                        .type(isSelected ? .rowStrong : .row)
                        .foregroundStyle(HG.ink)
                        .multilineTextAlignment(.leading)
                        .frame(maxWidth: .infinity, alignment: .leading)

                    Text(price)
                        .type(.mono)
                        .foregroundStyle(HG.muted)
                        .fixedSize(horizontal: true, vertical: false)
                }
            }
            .padding(.vertical, 8)
            .frame(minHeight: minHeight)
            .overlay(alignment: .top) { Rule() }
            .opacity(isPurchasing ? 0.5 : 1)
        }
        .buttonStyle(.row)
        .disabled(isPurchasing)
        .animation(reduceMotion ? nil : .snappy(duration: 0.2), value: selectedID)
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(isSelected ? [.isButton, .isSelected] : .isButton)
    }

    private func tiersBottom(selectedProduct: Product?, chosenPrice: String) -> some View {
        VStack(spacing: 10) {
            statusLines

            if isStoreUnavailable {
                Text(tipJar.hasNoStore ? Copy.Tip.noStore : Copy.Tip.notAvailable)
                    .type(.small)
                    .foregroundStyle(HG.muted)
                    .frame(maxWidth: .infinity, alignment: .leading)
                if tipJar.hasNoStore {
                    Button(Copy.Tip.tryAgain) { Task { await tipJar.loadProducts() } }
                        .buttonStyle(.quiet(HG.accentText, .small, alignment: .leading))
                        .disabled(tipJar.isLoadingProducts)
                }
            }

            VStack(spacing: 6) {
                Button {
                    guard let selectedProduct else { return }
                    tapHapticCount += 1
                    Task { await tipJar.purchase(selectedProduct) }
                } label: {
                    Text(chosenPrice.isEmpty ? Copy.Screen.labelTip : Copy.Screen.labelTip2("\(chosenPrice)"))
                }
                .buttonStyle(.pill(.filled))
                .disabled(selectedProduct == nil || isPurchasing || isStoreUnavailable)

                Button(action: close) {
                    Text(Copy.Screen.labelNotNow)
                        .frame(maxWidth: .infinity)
                }
                .buttonStyle(.quiet())
            }
        }
    }

    private var thankYouContent: some View {
        VStack(spacing: 0) {
            BlackHoleView(
                state: tipJar.justDonated ? .opening : .idle,
                size: 240,
                framing: .open,
                touch: .turnAndRipple
            )
            .padding(.top, 40)

            Text(Copy.Screen.labelThankYou)
                .type(.serifTitle)
                .foregroundStyle(HG.ink)
                .multilineTextAlignment(.center)
                .padding(.top, 20)
                .accessibilityAddTraits(.isHeader)

            Text(
                tipJar.justDonated
                    ? Copy.Screen.labelYourTipHelpsKeepHypergravityAndThe
                    : Copy.Screen.labelYouVeAlreadySupportedHypergravityTheApp
            )
            .type(.body)
            .foregroundStyle(HG.muted)
            .multilineTextAlignment(.center)
            .padding(.top, 12)
        }
        .frame(maxWidth: .infinity)
        .padding(.horizontal, Space.side)
    }

    private var thankYouBottom: some View {
        VStack(spacing: 10) {
            statusLines

            VStack(spacing: 6) {
                Button(Copy.Screen.labelDone, action: close)
                    .buttonStyle(.pill(.filled))

                Button {
                    isTippingAgain = true
                } label: {
                    Text(Copy.Screen.labelLeaveAnotherTip)
                        .frame(maxWidth: .infinity)
                }
                .buttonStyle(.quiet())
            }
        }
    }

    @ViewBuilder
    private var statusLines: some View {
        if let statusMessage = tipJar.statusMessage {
            Text(statusMessage)
                .type(.small)
                .foregroundStyle(HG.muted)
                .frame(maxWidth: .infinity, alignment: .leading)
        }

        if let errorMessage = tipJar.errorMessage {
            ProblemText(errorMessage)
        }
    }

    private func close() {
        tipJar.dismissPrompt()
        dismiss()
    }
}
