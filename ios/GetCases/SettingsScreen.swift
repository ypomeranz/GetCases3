import SwiftUI

struct SettingsScreen: View {
    @Environment(AppState.self) private var app
    @Environment(\.dismiss) private var dismiss
    @State private var deleted = false

    var body: some View {
        @Bindable var choices = app.choices
        NavigationStack {
            Form {
                Section("Open a case as") {
                    Picker("Open a case as", selection: $choices.scanFirst) {
                        Text("Text").tag(false)
                        Text("PDF").tag(true)
                    }
                    .pickerStyle(.segmented)
                }
                Section("Text size") {
                    Slider(value: Binding { Double(choices.textSize) } set: { choices.textSize = Int($0) },
                           in: 13...27, step: 1) { Text("Text size") }
                    Text("The judicial Power of the United States")
                        .font(.custom("Charter-Roman", fixedSize: CGFloat(choices.textSize)))
                }
                Section("Appearance") {
                    Picker("Appearance", selection: $choices.theme) {
                        Text("Phone’s").tag("")
                        Text("Light").tag("light")
                        Text("Dark").tag("dark")
                    }
                    .pickerStyle(.segmented)
                }
                Section {
                    Picker("Cite state cases by", selection: Binding { app.stateNumbers } set: { on in
                        app.stateNumbers = on
                        Task { await Engine.shared.citeByStateNumbers(on) }
                    }) {
                        Text("Reporter").tag(false)
                        Text("State’s number").tag(true)
                    }
                    .pickerStyle(.segmented)
                } header: { Text("Cite state cases by") } footer: {
                    Text(app.stateNumbers ? "2016 UT 20, 372 P.3d 629: as the states’ own courts want it."
                        : "372 P.3d 629 (Utah 2016): as most federal courts do.")
                }
                Token()
                Section {
                    Button(deleted ? "Saved copies deleted" : "Delete saved copies") {
                        Task { await Engine.shared.clearKept(); deleted = true }
                    }
                    .disabled(deleted)
                } header: { Text("Saved copies") } footer: {
                    Text("The last cases and statutes read are kept on the phone, to open at once and without a "
                        + "connection.")
                }
                Section {} footer: {
                    Text("GetCases \(Self.version). Texts are from Google Scholar, static.case.law and "
                        + "CourtListener; scans from the Library of Congress, GovInfo, static.case.law and the "
                        + "Supreme Court; statutes from the Office of the Law Revision Counsel, eCFR and Cornell "
                        + "LII. Check what you cite against the official source.")
                }
            }
            .scrollContentBackground(.hidden)
            .background(.raised)
            .navigationTitle("Settings")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Done") { dismiss() } } }
            .onChange(of: choices.textSize) { app.look() }
        }
        .tint(.accent)
        .preferredColorScheme(["light": .light, "dark": .dark][choices.theme])
    }

    private static var version: String {
        Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? ""
    }
}

/// CourtListener's, which the reader may give the app.
private struct Token: View {
    @Environment(AppState.self) private var app
    @State private var typed = ""
    @State private var wrong = ""
    @State private var asking = false

    var body: some View {
        Section {
            if app.hasToken {
                Button("Remove the token", role: .destructive) {
                    Task { _ = await Engine.shared.setToken(""); app.hasToken = false }
                }
            } else {
                SecureField("API token", text: $typed)
                    .textInputAutocapitalization(.never).autocorrectionDisabled()
                    .onChange(of: typed) { wrong = "" }
                Button(asking ? "Checking…" : "Save") {
                    asking = true
                    Task {
                        wrong = await Engine.shared.setToken(typed.trimmingCharacters(in: .whitespacesAndNewlines))
                        asking = false
                        if wrong.isEmpty { (app.hasToken, typed) = (true, "") }
                    }
                }
                .disabled(typed.isEmpty || asking)
                Button("Get a token") {
                    app.browse("https://www.courtlistener.com/help/api/rest/#permissions")
                }
            }
        } header: { Text("CourtListener") } footer: {
            if !wrong.isEmpty { Text(wrong).foregroundStyle(.red) }
            else if app.hasToken { Text("A token is saved: searches and texts use CourtListener too.") }
            else {
                Text("With a free API token, cases are searched for on CourtListener too, and its text is read "
                    + "where Google Scholar cannot be.")
            }
        }
    }
}
