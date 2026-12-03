# Minimal branded template skeleton

Gmail-safe: tables, inline styles, no `<style>` block, no background-image.

```html
---
name: <slug>
kind: branded-html
use: after a reply, or as the deck cover — not for a cold first touch
category: Sponsor
subject: "{{company}} — <event> partnership"
---
<!DOCTYPE html>
<html lang="en" xmlns="http://www.w3.org/1999/xhtml">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"></head>
<body style="margin:0;padding:0;background-color:#eef2fb;">
<div style="display:none;max-height:0;overflow:hidden;">Preheader text goes here.</div>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background-color:#eef2fb;">
  <tr><td align="center" style="padding:24px 12px 8px 12px;">
    <table role="presentation" width="600" cellpadding="0" cellspacing="0" border="0"
           style="width:600px;max-width:600px;background-color:#ffffff;border-radius:12px;overflow:hidden;">
      <tr><td style="padding:0;line-height:0;">
        <img src="{{asset_base}}header.jpg" width="600" alt="ORG"
             style="display:block;width:100%;max-width:600px;height:auto;border:0;">
      </td></tr>
      <tr><td style="padding:30px 34px;font-family:Georgia,'Times New Roman',serif;font-size:16px;line-height:1.62;color:#12203f;">
        <p style="margin:0 0 16px 0;">Hi {{contact_first}},</p>
        <p style="margin:0 0 16px 0;">{{personal_line}}</p>
        <p style="margin:0 0 22px 0;">Body copy. Packages start at <strong>{{package_price}}</strong>.</p>
      </td></tr>
      <tr><td align="left" style="padding:0 34px 26px 34px;">
        <table role="presentation" cellpadding="0" cellspacing="0" border="0"><tr>
          <td align="center" bgcolor="#0d4fe2" style="border-radius:8px;">
            <a href="{{primer_link}}" style="display:inline-block;padding:13px 26px;font-family:Arial,Helvetica,sans-serif;font-size:15px;font-weight:bold;color:#ffffff;text-decoration:none;border-radius:8px;">{{cta_label}}</a>
          </td>
        </tr></table>
      </td></tr>
      <tr><td style="padding:0 34px 26px 34px;font-family:Georgia,serif;font-size:15px;line-height:1.6;color:#12203f;">
        <p style="margin:0;">{{from_name}}<br>{{from_role}}<br>{{from_phone}}</p>
      </td></tr>
      <tr><td style="padding:0;line-height:0;">
        <img src="{{asset_base}}footer.jpg" width="600" alt="ORG"
             style="display:block;width:100%;max-width:600px;height:auto;border:0;">
      </td></tr>
    </table>
    <table role="presentation" width="600" cellpadding="0" cellspacing="0" border="0" style="width:600px;">
      <tr><td style="padding:14px 10px 26px 10px;font-family:Arial,sans-serif;font-size:11px;line-height:1.55;color:#6b7280;text-align:center;">
        {{optout_line}}<br>Org name{{org_address}}
      </td></tr>
    </table>
  </td></tr>
</table>
</body>
</html>
```

Rules that keep it rendering: 600 px single column, every layout table `role="presentation"`,
all styling inline, images `display:block` with `width:100%` and explicit `alt`, one CTA.
