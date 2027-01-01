import type { Messages } from "./ja";

/**
 * English messages.
 *
 * The shape is checked against `ja.ts` (`Messages`), so adding a key without a
 * translation is a **compile error**. That is the point: missing translations
 * must not be something you find by looking at the screen.
 */
export const en: Messages = {
  common: {
    save: "Save",
    cancel: "Cancel",
    create: "Create",
    edit: "Edit",
    delete: "Delete",
    close: "Close",
    retry: "Retry",
    saving: "Saving…",
    creating: "Creating…",
    loading: "Loading…",
    rows: "{count} rows",
    notImported: "Not imported",
    required: "Required",
    none: "(none)",
    unset: "Not set",
    language: "Language",
    japanese: "日本語",
    english: "English",
    selected: "{count} selected",
    deleteSelected: "Delete selected",
    deleteSelectedTitle: "Delete {count} rows",
    deleteSelectedBody:
      "This cannot be undone. Rows referenced by other data are kept, and the reason is listed.",
    deleting: "Deleting… {done}/{total}",
    deleteResult: "Deleted {ok} rows",
    deleteFailedRows: "Rows that could not be deleted",
    clearSelection: "Clear selection",
  },

  nav: {
    projects: "Projects",
    dashboard: "Dashboard",
    newGtfs: "+ New GTFS",
    users: "Users",
    gisLayers: "GIS layers",
    settings: "Settings",
    audit: "Audit log",
    jobs: "Jobs",
    manual: "Manual",
    feedback: "Report a bug or request",
    feedbackForm: "EvoLiNQ website form",
    feedbackIssue: "GitHub issue",
    logout: "Sign out",
    overview: "Overview",
    map: "Map",
    readings: "Readings",
    fares: "Fares",
    import: "Import",
    validation: "Quality check",
    tables: "GTFS tables",
    dataset: "Dataset",
    changePassword: "Change password",
    mfaSettings: "MFA settings",
    routingKey: "Routing engine settings",
    loggingOut: "Signing out…",
    mainNav: "Main navigation",
    datasetNav: "Dataset navigation",
    tableList: "Table list",
    export: "Export",
    tripEditor: "Edit trips",
    stopTimetable: "Stop timetable",
    myTimetable: "My timetable",
    datasetDiff: "Revision diff",
    groupCreate: "Build",
    groupConfirm: "Verify",
    groupResidents: "Resident services",
    creationChecklist: "Build GTFS",
  },

  company: {
    providedBy: "Built and operated by",
    name: "EvoLiNQ Inc.",
    about: "About us",
    contact: "Talk to us",
    opensInNewTab: " (opens in a new tab)",
    footerNav: "Links to the operating company",
  },

  legal: {
    thirdPartyLicenses: "Third-party licenses",
    footerNav: "Licenses and copyright",
  },

  groups: {
    agency: "Agency & feed",
    stops: "Stops",
    routes: "Routes & shapes",
    schedule: "Calendar, trips & times",
    fares: "Fares",
    translations: "Translations & readings",
    legacy_jp: "GTFS-JP legacy",
    other: "Other",
  },

  export: {
    title: "Export GTFS",
    lead: "Bundles your edits into a ZIP. Column order follows the imported original, and columns outside the spec go back where they were.",
    targetSpec: "Target version",
    spec_gtfs_jp_4: "GTFS-JP 4.0",
    spec_gtfs_jp_4_detail:
      "For submission. Legacy-only files (agency_jp and friends) are left out; the basic 17 GTFS Static files are validated and editable.",
    spec_gtfs_jp_3: "GTFS-JP 3rd edition",
    spec_gtfs_jp_3_detail:
      "For consumers still on the older edition. Legacy files are included",
    spec_international: "GTFS Schedule (international)",
    spec_international_detail: "Validate against GTFS Schedule and exclude GTFS-JP fields and files.",
    spec_as_imported: "As imported",
    spec_as_imported_detail:
      "Same file set as the original (useful for diffing)",
    scopeNotice:
      "Scope: the 17 basic GTFS Static files of GTFS-JP 4.0. Fares V2, Flex, and unknown files are passed through from the original and marked unverified. GTFS Realtime is not supported.",
    skipValidation: "Skip validation before export",
    skipValidationHint:
      "Only for repeated exports of large feeds. By default we validate first",
    run: "Export",
    running: "Exporting…",
    errorsNotice:
      "Outputs with validation errors are not compliant (the count is kept in history). They are still allowed by default so you can fix a broken feed locally.",
    result: "Export complete",
    download: "Download",
    history: "Export history",
    noHistory: "Nothing exported yet.",
    files: "{count} files",
    errorCount: "{count} errors",
    compliance_compliant: "Compliant (verified)",
    compliance_errors: "Not compliant (errors)",
    compliance_unverified: "Not verified",
    compliance_not_applicable: "Not a compliance target",
    deleted: "The file has been deleted",
    deleteFile: "Delete file",
    checksum: "SHA-256",
    failed: "Export failed",
  },

  errors: {
    loadFailed: "Could not load.",
    requestId: "Request ID",
  },

  stopTimetable: {
    headway: "{start} to {end} (every {interval})",
    title: "Stop timetable",
    lead: "Pick a stop to list its departures grouped by route, direction, and day-of-week pattern. Ready to print as a PDF.",
    pickStopHint: "Search for a stop to select it.",
    downloadPdf: "Download PDF",
    downloadExcel: "Download Excel",
    creating: "Generating…",
    noDepartures: "No trips pass through this stop.",
    loadFailed: "Could not load the timetable.",
    generatedOn: "Generated",
    revisionDate: "Revision",
    revisionDateUnset: "Not set",
  },

  myTimetable: {
    title: "My timetable",
    lead: "Add stops and routes/directions to combine them into a single PDF.",
    titleLabel: "Title",
    add: "Add",
    added: "Added",
    selectedCount: "Selected entries ({count})",
    empty: "Nothing added yet.",
    remove: "Remove",
    createPdf: "Create PDF",
    createExcel: "Create Excel",
    creating: "Generating…",
    noDepartures: "No trips pass through this stop.",
    loadFailed: "Could not load the timetable.",
    generatedOn: "Generated",
    revisionDate: "Revision",
    revisionDateUnset: "Not set",
  },

  datasetDiff: {
    title: "Revision diff",
    lead: 'Treating this dataset as "before", pick the dataset to compare it against ("after"). Routes, stops, calendars, and trips are matched by their natural key.',
    pickTarget: "Compare against (after)",
    pickTargetPlaceholder: "Choose one",
    noCandidates:
      "There is no dataset to compare against yet. Import or create a new " +
      "GTFS to use as the \"after\" revision.",
    noCandidatesAction: "Import or create a new GTFS",
    loadFailed: "Could not load the comparison.",
    table_routes: "Routes",
    table_stops: "Stops",
    table_services: "Calendars",
    table_trips: "Trips",
    added: "Added",
    removed: "Removed",
    changed: "Changed",
    unchanged: "{count} unchanged",
    truncatedNotice:
      "Showing only part of the list because there are many rows.",
    noAdded: "No rows were added.",
    noRemoved: "No rows were removed.",
    noChanged: "No rows changed.",
    fieldChange: "{field}: {before} → {after}",
    stopTimesChanged: "Stop times changed",
    viewTripDetail: "View detail",
    tripDetailTitle: "Stop times for trip {tripId} (before / after)",
    stopSequence: "#",
    stopName: "Stop",
    arrival: "Arrival",
    departure: "Departure",
    close: "Close",
    empty: "(none)",
  },

  creationChecklist: {
    title: "Build GTFS",
    lead: "A recommended order for building a GTFS feed from scratch. Steps that are already set up get a checkmark.",
    loadFailed: "Could not load the dataset.",
    done: "Done",
    pending: "Not set",
    optional: "Optional",
    goTo: "Go to this screen",
    stepAgency: "Agency info",
    stepAgencyDetail: "The starting point. Depends on nothing else.",
    stepStops: "Stops",
    stepStopsDetail: "Can be built from location data alone.",
    stepServices: "Service IDs",
    stepServicesDetail:
      "Doesn't depend on stops or routes. Decide this before trips. " +
      "Create a service_id (e.g. Weekday, Weekend/Holiday). " +
      "Pick a suggestion or type your own.",
    stepCalendar: "Calendar pattern (calendar.txt)",
    stepCalendarDetail:
      "Set the weekday pattern (running/not running Mon-Sun) for each " +
      "service ID. Open it via the 📅 link on each row (Calendar Editor).",
    stepCalendarDates: "Calendar exceptions (calendar_dates.txt)",
    stepCalendarDatesDetail:
      "Set exceptions to the weekday pattern, such as extra service on " +
      "holidays or suspensions on specific dates. Same screen (📅) as the pattern.",
    stepRoutes: "Routes",
    stepRoutesDetail: "References agency info.",
    stepShapes: "Shapes",
    stepShapesDetail:
      "Draws the path on the map. Can be done before or after trips.",
    stepTrips: "Trips & stop times",
    stepTripsDetail:
      "Can only be built once routes, calendar, and stops all exist.",
    stepFares: "Fares",
    stepFaresDetail: "References routes and zones (stops).",
    stepReadings: "Readings & translations",
    stepReadingsDetail:
      "Easier to fill in once stop and route names are finalized.",
    stepValidation: "Quality check",
    stepValidationDetail: "Confirm there are no errors.",
    stepExport: "Export",
    stepExportDetail: "Bundle the GTFS into a ZIP.",
  },
};
