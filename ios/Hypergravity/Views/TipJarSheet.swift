import SwiftUI
import StoreKit

struct TipJarSheet: View {
    @EnvironmentObject private var tipJar: TipJarManager
    @Environment(\.dismiss) private var dismiss

    @State private var shockwaveTrigger: Int = 0
    @State private var tapHapticCount: Int = 0
    @State private var celebrationHapticCount: Int = 0

    private var showingThankYou: Bool {
        tipJar.justDonated || tipJar.hasDonated
    }

    private let columns = [
        GridItem(.flexible(), spacing: 12),
        GridItem(.flexible(), spacing: 12)
    ]

    var body: some View {
        NavigationStack {
            ZStack {
                CosmicBackgroundView(accentGlow: showingThankYou ? HGTheme.amberGold : HGTheme.cyan)

                ScrollView {
                    VStack(spacing: 20) {
                        heroSection

                        if tipJar.justDonated {
                            celebrationCard
                        } else {
                            if tipJar.hasDonated {
                                supporterBadgeBanner
                            }
                            tierGridSection
                        }

                        if let statusMessage = tipJar.statusMessage {
                            NoticeCard(
                                systemImage: "hourglass",
                                title: "Pending Approval",
                                message: statusMessage,
                                tint: HGTheme.amberGold
                            )
                        }

                        if let errorMessage = tipJar.errorMessage {
                            NoticeCard(
                                systemImage: "exclamationmark.triangle.fill",
                                title: "Could Not Complete Tip",
                                message: errorMessage,
                                tint: HGTheme.danger
                            )
                        }

                        if tipJar.hasLoadedProducts && tipJar.products.isEmpty && !tipJar.justDonated {
                            NoticeCard(
                                systemImage: "info.circle.fill",
                                title: "App Store Tip Jar",
                                message: "Tip Jar activates once live on the App Store / TestFlight. Thank you for supporting Hypergravity!",
                                tint: HGTheme.cyan
                            )
                        }

                        footerActionButton
                    }
                    .padding(.horizontal, 20)
                    .padding(.top, 8)
                    .padding(.bottom, 28)
                }
            }
            .navigationTitle("Support Hypergravity")
            .navigationBarTitleDisplayMode(.inline)
            .toolbarBackground(.hidden, for: .navigationBar)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Close") {
                        tipJar.dismissPrompt()
                        dismiss()
                    }
                    .foregroundStyle(HGTheme.textSecondary)
                }
            }
            .sensoryFeedback(.impact(flexibility: .soft, intensity: 0.7), trigger: tapHapticCount)
            .sensoryFeedback(.success, trigger: celebrationHapticCount)
            .onChange(of: tipJar.justDonated) { _, donated in
                if donated {
                    shockwaveTrigger += 1
                    celebrationHapticCount += 1
                }
            }
            .task {
                if tipJar.products.isEmpty {
                    await tipJar.loadProducts()
                }
            }
        }
    }

    // MARK: - Hero

    private var heroSection: some View {
        VStack(spacing: 12) {
            BlackHoleView(
                mode: tipJar.justDonated ? .streaming : (tipJar.purchasingProductID != nil ? .thinking : .hero),
                size: 136,
                interactive: true,
                showStarfield: true,
                shockwaveTrigger: shockwaveTrigger
            )

            VStack(spacing: 6) {
                Text(tipJar.justDonated ? "Thank You, Supporter!" : "Keep Hypergravity Free & Local")
                    .font(.title3.weight(.bold))
                    .foregroundStyle(HGTheme.textPrimary)
                    .multilineTextAlignment(.center)

                Text(
                    tipJar.justDonated
                        ? "Your tip helps keep the free Wormhole LTE relay humming and fuels independent local AI development. We will never prompt you again."
                        : "Hypergravity is 100% free & local. If it's useful to you, leave a tip ($1 minimum) to help keep the free Wormhole LTE relay running. Tip once and we'll never ask again."
                )
                .font(.footnote)
                .foregroundStyle(HGTheme.textSecondary)
                .multilineTextAlignment(.center)
                .fixedSize(horizontal: false, vertical: true)
            }
        }
        .padding(.horizontal, 6)
    }

    // MARK: - Supporter Banner

    private var supporterBadgeBanner: some View {
        HStack(spacing: 10) {
            Image(systemName: "heart.circle.fill")
                .font(.title3)
                .foregroundStyle(HGTheme.amberGold)
            VStack(alignment: .leading, spacing: 2) {
                Text("Supporter Unlocked")
                    .font(.subheadline.weight(.semibold))
                    .foregroundStyle(HGTheme.textPrimary)
                Text("Thank you for backing Hypergravity. Tip prompts are permanently off.")
                    .font(.caption)
                    .foregroundStyle(HGTheme.textSecondary)
            }
            Spacer(minLength: 0)
        }
        .padding(14)
        .cosmicGlassCard(cornerRadius: 16, elevated: true, highlightColor: HGTheme.amberGold)
    }

    // MARK: - Celebration Card

    private var celebrationCard: some View {
        VStack(spacing: 14) {
            Image(systemName: "sparkles")
                .font(.system(size: 30, weight: .semibold))
                .foregroundStyle(HGTheme.amberGold)
                .shadow(color: HGTheme.amberGold.opacity(0.65), radius: 10)

            Text("Supermassive Gratitude")
                .font(.headline)
                .foregroundStyle(HGTheme.textPrimary)

            Text("You're officially a Hypergravity Supporter. Enjoy zero-knowledge local AI from anywhere.")
                .font(.footnote)
                .foregroundStyle(HGTheme.textSecondary)
                .multilineTextAlignment(.center)
        }
        .frame(maxWidth: .infinity)
        .padding(22)
        .cosmicGlassCard(cornerRadius: 20, elevated: true, highlightColor: HGTheme.amberGold)
    }

    // MARK: - 4-Tier Grid

    private var tierGridSection: some View {
        let productsByID = tipJar.productsByID
        return LazyVGrid(columns: columns, spacing: 12) {
            ForEach(TipJarManager.tiers) { tier in
                let product = productsByID[tier.id]
                tierCard(tier: tier, product: product)
            }
        }
    }

    private func tierCard(tier: TipTierDescriptor, product: Product?) -> some View {
        let isPurchasing = tipJar.purchasingProductID == tier.id
        let isAnyPurchasing = tipJar.purchasingProductID != nil
        let isAvailable = product != nil
        let displayTitle = product?.displayName ?? tier.title
        let displaySubtitle = product?.description ?? tier.subtitle
        let displayPrice = product?.displayPrice ?? tier.fallbackPrice
        let highlightColor: Color? = tier.isPopular ? HGTheme.cyan : nil

        return Button {
            tapHapticCount += 1
            shockwaveTrigger += 1
            if let product {
                Task { await tipJar.purchase(product) }
            }
        } label: {
            VStack(alignment: .leading, spacing: 10) {
                HStack(alignment: .center) {
                    ZStack {
                        Circle()
                            .fill((tier.isPopular ? HGTheme.cyan : HGTheme.accent).opacity(0.18))
                            .frame(width: 34, height: 34)
                        Image(systemName: tier.systemImage)
                            .font(.system(size: 15, weight: .semibold))
                            .foregroundStyle(tier.isPopular ? HGTheme.cyan : HGTheme.accent)
                    }

                    Spacer()

                    if isPurchasing {
                        ProgressView()
                            .controlSize(.small)
                            .tint(HGTheme.cyan)
                    } else {
                        Text(displayPrice)
                            .font(.subheadline.weight(.bold).monospacedDigit())
                            .foregroundStyle(tier.isPopular ? .black : HGTheme.textPrimary)
                            .padding(.horizontal, 10)
                            .padding(.vertical, 5)
                            .background(
                                tier.isPopular ? HGTheme.cyan : Color.white.opacity(0.10),
                                in: Capsule()
                            )
                    }
                }

                VStack(alignment: .leading, spacing: 4) {
                    Text(displayTitle)
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(HGTheme.textPrimary)
                        .lineLimit(2)
                        .minimumScaleFactor(0.9)

                    Text(displaySubtitle)
                        .font(.caption)
                        .foregroundStyle(HGTheme.textSecondary)
                        .lineLimit(3)
                        .fixedSize(horizontal: false, vertical: true)
                }

                Spacer(minLength: 0)
            }
            .frame(maxWidth: .infinity, minHeight: 138, alignment: .topLeading)
            .padding(14)
            .cosmicGlassCard(
                cornerRadius: 18,
                elevated: tier.isPopular,
                highlightColor: highlightColor
            )
            .opacity(isAvailable ? 1.0 : 0.78)
        }
        .buttonStyle(PressableCardStyle())
        .disabled(!isAvailable || isAnyPurchasing)
    }

    // MARK: - Footer

    private var footerActionButton: some View {
        Button {
            tipJar.dismissPrompt()
            dismiss()
        } label: {
            Text(tipJar.justDonated ? "Back to Hypergravity" : (tipJar.products.isEmpty ? "Maybe Later" : "Not now"))
        }
        .buttonStyle(.hg(tipJar.justDonated ? .filled : .plain, tint: tipJar.justDonated ? HGTheme.amberGold : HGTheme.textSecondary))
    }
}
