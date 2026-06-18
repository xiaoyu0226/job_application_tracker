# Job Application Tracker

A local Python GUI for tracking job applications without a database.

## Features

- Add a job application with:
  - required resume
  - optional cover letter
  - job link
  - auto-filled company and job title from the link when possible
  - optional additional details
- Auto-saves the applied date when you create a record
- Colors each row by status:
  - blue = submitted
  - orange = progressing or unknown
  - green = offer
  - red = rejected
- Expands each row on click to show details and the clickable application link
- Saves uploaded files into a company/job-specific folder
- Writes a plain text log of applications and dates
- Filters applications by:
  - past 7 days
  - past 2 weeks
  - past 30 days
  - past 3 months

## Run

```bash
python3 /Users/xiaoyu/Documents/Playground/job_application_tracker/main.py
```

## Saved data

- JSON data: `/Users/xiaoyu/Documents/Playground/job_application_tracker/data/applications.json`
- Text log: `/Users/xiaoyu/Documents/Playground/job_application_tracker/data/application_log.txt`
- Uploaded documents: `/Users/xiaoyu/Documents/Playground/job_application_tracker/data/applications/`
