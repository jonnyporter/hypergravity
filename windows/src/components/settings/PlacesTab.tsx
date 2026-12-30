import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../../api/client";
import { openWindow } from "../../api/native";
import { again } from "../../model/again";
import { count, parseTime } from "../../model/words";
import { useApp, wordsOf } from "../../state/app";
import { HGIcon } from "../Icons";
import type { DeviceRights } from "../../types/hypergravity";
import { MacLabel, MenuButton, ProblemLine, Quiet } from "../mac";
import { confirmed } from "../SureModal";
import { isRouteMissing } from "./helper";
import { Note, Said } from "./parts";
import { RIGHTS, rightsLabel, routeLabel, type Place, type PlaceDevice } from "./wire";

interface GuestLink {
  id: string;
  session_title?: string;
  expires_at?: string;
  revoked_at?: string | null;
  waiting_suggestions?: number;
}

const SEARCH_FROM = 6;
const FOLD_AT = 8;

const STATES: Record<string, string> = { checking: "Checking computer", helper_missing: "Hypergravity not installed", needs_removal: "Needs removal" };
const stateLabel = (place: Place) => (place.state === "ready" ? null : STATES[place.state] ?? "Offline");
const isWindows = (place: Place) => place.os?.toLowerCase() === "windows";
const isSsh = (place: Place) => place.kind === "ssh";
const isLocal = (place: Place) => place.id === "local" || place.kind === "local" || place.kind === "this_mac";

function computerLabel(place: Place): string {
  if (isWindows(place)) return "Windows PC";
  return isSsh(place) ? "SSH" : "Paired computer";
}

/** "Windows PC, Same network" */
function routeSummary(place: Place): string {
  if (isSsh(place)) return ["SSH", [place.os, place.arch].filter(Boolean).join(" ")].filter(Boolean).join(", ");
  if (place.route) return `${computerLabel(place)}, ${routeLabel(place.route)}`;
  return isWindows(place) ? computerLabel(place) : stateLabel(place) ?? computerLabel(place);
}

function reasonOf(place: Place): string | null {
  if (place.state === "ready") return null;
  return place.missing?.join(", ") || place.detail || stateLabel(place);
}

function factsOf(place: Place): Array<[string, string]> {
  const { preflight: found } = place;
  const free = place.free_disk_gb ?? found?.free_disk_gb;
  const rows: Array<[string, string | null | undefined]> = [
    ["Platform", [isWindows(place) ? "Windows PC" : place.os ?? found?.os, place.arch ?? found?.arch].filter(Boolean).join(" ")],
    ["SSH host", place.host],
    ["Hypergravity", place.helper_version],
    ["Python", found?.python_version],
    ["Git", found?.git_version],
    ["Free disk space", free == null ? null : `${free.toLocaleString("en-US", { maximumFractionDigits: 1 })} GB`],
    ["Model runner", found?.has_engine == null ? null : found.has_engine ? "Available" : "Not installed"],
    ["Missing", place.missing?.join(", ")],
  ];
  return rows.filter((row): row is [string, string] => Boolean(row[1]));
}

function matches(place: Place, query: string): boolean {
  const words = [place.name, place.id, place.host, computerLabel(place), place.os, place.arch, ...(place.models ?? []).flatMap((one) => [one.id, one.name]), ...(place.agents ?? []).flatMap((one) => [one.id, one.name])];
  return words.some((word) => word?.toLowerCase().includes(query));
}

function expiryText(link: GuestLink): string {
  const left = ((parseTime(link.expires_at)?.getTime() ?? Date.now()) - Date.now()) / 60_000;
  const span = left >= 1440 ? count(Math.floor(left / 1440), "day") : left >= 60 ? count(Math.floor(left / 60), "hour") : count(Math.max(1, Math.round(left)), "minute");
  return `Expires in ${span}`;
}
const isOpen = (link: GuestLink) => !link.revoked_at && !((parseTime(link.expires_at)?.getTime() ?? Infinity) <= Date.now());

/** The other computers, the paired devices, and the links of guests. */
export function PlacesTab() {
  const isConnected = useApp((state) => state.isConnected);
  const [places, setPlaces] = useState<Place[]>([]);
  const [devices, setDevices] = useState<PlaceDevice[]>([]);
  const [links, setLinks] = useState<GuestLink[]>([]);
  const [isSupported, setIsSupported] = useState<boolean | null>(null);
  const [loadProblem, setLoadProblem] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [isBusy, setIsBusy] = useState(false);
  const [detail, setDetail] = useState<Place | null>(null);
  const [isAdding, setIsAdding] = useState(false);
  const [invitation, setInvitation] = useState("");
  const [host, setHost] = useState("");
  const [query, setQuery] = useState("");
  const [isExpanded, setIsExpanded] = useState(false);
  const revision = useRef(0);

  const reload = useCallback(async () => {
    const mine = ++revision.current;
    try {
      const found = await api.listPlaces().catch((error) => {
        if (isRouteMissing(error)) return null;
        throw error;
      });
      if (mine !== revision.current) return;
      setIsSupported(found !== null);
      setPlaces((found ?? []) as unknown as Place[]);
      const paired = await api.getDevices();
      const guests = await api.listGuests().catch(() => ({ links: [] }));
      if (mine !== revision.current) return;
      setDevices(paired as PlaceDevice[]);
      setLinks(((guests.links ?? []) as GuestLink[]).filter(isOpen));
      setLoadProblem(null);
    } catch (error) {
      if (mine === revision.current) setLoadProblem(wordsOf(error));
    }
  }, []);
  useEffect(() => {
    if (!isConnected || isBusy) return;
    void reload();
    return again(8000, reload);
  }, [isBusy, isConnected, reload]);

  const closeForm = () => {
    setIsAdding(false);
    setInvitation("");
    setHost("");
    setProblem(null);
  };
  const change = async (work: () => Promise<unknown>) => {
    if (isBusy || !isConnected) return;
    revision.current += 1;
    setIsBusy(true);
    setProblem(null);
    try {
      await work();
    } catch (error) {
      setProblem(wordsOf(error));
    } finally {
      setIsBusy(false);
    }
  };

  const at = (place: Place, rest = "") => `/api/places/${encodeURIComponent(place.id)}${rest}`;
  const forget = (place: Place) =>
    change(() => confirmed({ title: `Remove ${place.name}?`, confirmLabel: "Remove computer", check: { method: "DELETE", path: at(place) } }, (code) => api.removePlace(place.id, code)));
  const removeHelper = (place: Place) =>
    change(() =>
      confirmed({ title: `Remove Hypergravity from ${place.name}?`, confirmLabel: "Remove helper", check: { method: "DELETE", path: at(place, "/helper?confirmed=true") } }, (code) =>
        api.removePlaceHelper(place.id, true, code)
      )
    );
  const installHelper = (place: Place) =>
    change(() =>
      confirmed({ title: `Install Hypergravity on ${place.name}?`, confirmLabel: "Install helper", check: { method: "POST", path: at(place, "/install"), body: { confirmed: true } } }, (code) =>
        api.installPlaceHelper(place.id, { confirmed: true }, code)
      )
    );
  const pairComputer = (uri: string) =>
    change(async () => {
      const answer = await confirmed({ title: "Pair this computer?", confirmLabel: "Allow full access", check: { method: "POST", path: "/api/places/mac", body: { uri } } }, (code) => api.addMacPlace(uri, code));
      if (answer) closeForm();
    });
  const setRights = (device: PlaceDevice, rights: DeviceRights) =>
    change(() =>
      confirmed({ title: `Change access for ${device.name}?`, confirmLabel: "Change access", check: { method: "PATCH", path: `/api/devices/${encodeURIComponent(device.id)}`, body: { rights } } }, (code) =>
        api.updateDevice(device.id, { rights }, code)
      )
    );
  const revoke = (link: GuestLink) =>
    change(() =>
      confirmed({ title: "Revoke guest link?", confirmLabel: "Revoke guest link", destructive: true, check: { method: "DELETE", path: `/api/guests/${encodeURIComponent(link.id)}` } }, (code) =>
        api.revokeGuest(link.id, code)
      )
    );

  const isOff = isBusy || !isConnected;
  const others = places.filter((place) => !isLocal(place));
  const wanted = query.trim().toLowerCase();
  const found = wanted ? others.filter((place) => matches(place, wanted)) : others;
  const shown = isExpanded ? found : found.slice(0, FOLD_AT);
  const pairButton = (
    <Quiet row tone="accent" disabled={isOff} onClick={() => void openWindow("pair")}>Pair a device</Quiet>
  );

  const computer = (place: Place) => {
    const reason = reasonOf(place);
    const known = detail?.id === place.id ? detail : null;
    return (
      <section key={place.id} className="set-place">
        <div className="set-place-head">
          {isWindows(place) && <HGIcon name="pc" size={18} />}
          <span>{place.name}</span>
          <small>{routeSummary(place)}</small>
        </div>
        {isWindows(place) && <Note>You can use its models here. Moving sessions and setting up SSH on Windows aren’t available yet.</Note>}
        {reason && reason !== routeSummary(place) && <p>{reason}</p>}
        {isConnected && place.state === "ready" && place.models?.filter((one) => one.loaded || one.state === "loaded").map((one) => <p key={one.id}>{one.name}</p>)}
        {known && factsOf(known).map(([title, value]) => <p key={title}>{`${title}  ${value}`}</p>)}
        {known?.projects?.map((project) => <p key={project.path} className="set-path" title={project.path}>{project.path}</p>)}
        <div className="set-place-acts">
          <Quiet disabled={isOff} onClick={() => void change(async () => setDetail((await api.getPlace(place.id)) as unknown as Place))}>Check again</Quiet>
          {isSsh(place) && !isWindows(place) && (place.helper_version ? (
            <Quiet disabled={isOff} onClick={() => void removeHelper(place)}>Remove Hypergravity</Quiet>
          ) : (
            <Quiet disabled={isOff} onClick={() => void installHelper(place)}>Install Hypergravity</Quiet>
          ))}
          <Quiet disabled={isOff} onClick={() => void forget(place)}>Forget place</Quiet>
        </div>
      </section>
    );
  };

  return (
    <div className="set-places">
      {!isConnected && <Said>{places.length ? "Showing last known computers while your computer is unreachable." : "Not connected"}</Said>}
      {isConnected && loadProblem && (
        <>
          <Note tone="bad">{loadProblem}</Note>
          <Quiet row tone="accent" onClick={() => void reload()}>Try again</Quiet>
        </>
      )}
      {problem && <ProblemLine text={problem} onClose={() => setProblem(null)} />}
      {isSupported === false && <Said>Update Hypergravity on your computer to manage places, device rights, and guest links.</Said>}
      {isSupported && (
        <>
          <header>
            <MacLabel>Computers</MacLabel>
            <Quiet row tone="accent" disabled={isOff} onClick={() => (isAdding ? closeForm() : setIsAdding(true))}>{isAdding ? "Cancel" : "Add place"}</Quiet>
            {!devices.length && !isAdding && pairButton}
          </header>
          {!isAdding && !others.length && <Note>Pair a computer or add one over SSH.</Note>}
          {isAdding && (
            <>
              <p>On the other computer, make a pairing link with Everything selected. Paste it here to use its models.</p>
              <form
                onSubmit={(event) => {
                  event.preventDefault();
                  if (invitation.trim()) void pairComputer(invitation.trim());
                }}
              >
                <input type="password" autoComplete="off" autoFocus className="set-plain-field" placeholder="Pairing link from another computer" aria-label="Pairing link from another computer" value={invitation} onChange={(event) => setInvitation(event.target.value)} />
                <Quiet type="submit" disabled={isOff || !invitation.trim()}>Pair device</Quiet>
              </form>
              <p>SSH setup works on macOS and Linux. It uses your SSH config, SSH agent and host keys.</p>
              <form
                onSubmit={(event) => {
                  event.preventDefault();
                  if (host.trim()) void change(async () => (await api.addSshPlace(host.trim()), closeForm()));
                }}
              >
                <input type="text" autoComplete="off" spellCheck={false} className="set-plain-field" placeholder="SSH alias" aria-label="SSH alias" value={host} onChange={(event) => setHost(event.target.value)} />
                <Quiet type="submit" disabled={isOff || !host.trim()}>Add place</Quiet>
              </form>
            </>
          )}
          {(others.length > SEARCH_FROM || query) && (
            <input type="text" spellCheck={false} className="set-plain-field" placeholder="Search places or models" aria-label="Search places or models" value={query} onChange={(event) => setQuery(event.target.value)} />
          )}
          {wanted && !found.length && <Note>No matching places or models</Note>}
          {shown.length > 0 && <div>{shown.map(computer)}</div>}
          {found.length > FOLD_AT && <Quiet onClick={() => setIsExpanded(!isExpanded)}>{isExpanded ? "Show fewer" : `Show all ${found.length}`}</Quiet>}
        </>
      )}
      {(devices.length > 0 || isSupported === false) && (
        <header>
          <MacLabel>{devices.length > 0 ? "Paired devices" : ""}</MacLabel>
          {pairButton}
        </header>
      )}
      {devices.map((device) => (
        <div key={device.id} className="set-paired">
          <span title={device.name}>{device.name}</span>
          <small>{device.connected ? (device.route ? routeLabel(device.route) : "Connected") : "Offline"}</small>
          <MenuButton
            label={`${rightsLabel(device.rights)}, ${device.name}`}
            entries={RIGHTS.map((right) => ({
              title: right.title,
              isOn: right.value === (device.rights ?? "all"),
              onChoose: () => void setRights(device, right.value),
            }))}
          >
            {rightsLabel(device.rights)}
          </MenuButton>
        </div>
      ))}
      {links.length > 0 && <MacLabel>Guest links</MacLabel>}
      {links.map((link) => (
        <div key={link.id} className="set-guest">
          <div>
            <span title={link.session_title}>{link.session_title}</span>
            <p>{expiryText(link)}</p>
            {Boolean(link.waiting_suggestions) && <p>{count(link.waiting_suggestions!, "suggestion")} waiting for review</p>}
          </div>
          <Quiet disabled={isOff} aria-label={`Revoke, ${link.session_title}`} onClick={() => void revoke(link)}>Revoke</Quiet>
        </div>
      ))}
    </div>
  );
}
