# QC website checks: Looker Studio connector

A Looker Studio Community Connector that reads a site's QC data feed. You get typed fields straight in Looker Studio:
dates, numbers and links, with sums and averages already set, and no Google Sheet in between.

| Data | What it holds |
|---|---|
| Every check (the trend) | One row per finished check: the date, pages, OK, redirect and error pages, health score, and problems found by severity |
| Open problems now | Each open problem's title, rule, severity, area, page type, pages affected, status, owner, open since, whether it came back, and an example page |
| Pages per segment | For the latest check: pages, OK, redirect, error and noindex pages, and pages with problems, per segment |

## 1. Make a feed link in QC

In QC, go to **More tools › Connections › Looker Studio / Google Sheets feed › Make a feed link**. Copy one of the three
links; any of them works. QC shows the link only once.

The QC address must be reachable from Google's servers over HTTPS. A QC that only runs on your own computer or office
network can't be reached.

## 2. Deploy the connector (once per Google account or organisation)

1. Open <https://script.google.com> and start a **New project**. Name it "QC website checks".
2. In **Project Settings**, tick **Show "appsscript.json" manifest file in editor**.
3. Paste in the two files from this folder:
   - `Code.gs` replaces the default `Code.gs`;
   - `appsscript.json` replaces the manifest.
4. Click **Deploy › New deployment**, choose the type **Add-on › Looker Studio connector** (in older editors it's
   "Deploy from manifest"), and copy the **Deployment ID**.
5. Open `https://lookerstudio.google.com/datasources/create?connectorId=<Deployment ID>`.

   To share the connector with your team, share the Apps Script project with them (view access), or publish it in
   your Google Workspace.

## 3. Add a data source

1. Paste the feed link and pick the data you want.
2. Click **Connect**, then **Create report**.
3. To show more than one kind of data, add a data source for each, using the same link.

Looker Studio's own data freshness setting controls how often it re-reads QC. The connector also keeps a copy for
10 minutes.

## Keep the link private

Anyone who has the feed link can read those three files. The connector stores the link in the data source's
settings, and people who can edit the data source can see it. Share reports with **viewer** access. If the link
leaks, replace it in QC (**Replace the link**) and paste the new one into the data source.

The feed only holds page addresses, numbers and problem titles, never page text.
